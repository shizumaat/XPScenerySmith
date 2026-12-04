"""Validate elevation continuity + grade across an X-Plane patch OSM.

Usage:
    python3 tools/check_grade.py <output.osm> [--max-grade 1.5]
                                                [--proximity-m 1.0]
                                                [--edge-step-m 0.5]
                                                [--top-n 10]
                                                [--strict]

Three checks are run on the per-vertex elevations encoded in the
patch (``altitude`` / ``altitude_high`` + ``altitude_low`` /
``node_altitudes`` tags):

1. **Within-shape grade.**  Every pair of vertices on the same way
   must obey ``|de| / dist <= max_grade%`` (default 1.5%).

2. **Cross-shape proximity.**  Two vertices on different ways that
   sit within ``proximity-m`` of each other should agree on
   elevation: max permitted step is the same grade rule applied to
   the (sub-metre) distance — effectively zero step for shared
   corners.  Catches "shape A's corner says X, shape B's matching
   corner says Y" desyncs.

3. **Vertex-to-edge step.**  For every vertex, find the closest
   edge of any OTHER way within 5 m, project the vertex onto that
   edge, and compute the elevation X-Plane would render for the
   *edge* at that projected position (linear interpolation between
   the edge's two endpoint elevations).  The vertex's elevation
   should match within ``edge-step-m`` (default 0.5 m).  Catches
   the "junction triangle 1 m below the sloped taxi rect next to
   it" case.

Exit code is 1 in ``--strict`` mode if any check has any violation
beyond its threshold; 0 otherwise.  Without ``--strict`` the tool
always exits 0 and only reports counts — useful as an informational
diagnostic.
"""
from __future__ import annotations

# The console is UTF-8 before anything prints (#171, #125): ONE derivation
# site, ``src/O4_Console_Encoding.py``.  Self-contained and ahead of every
# other import because a tool's own ``--help`` carries the house spelling
# (``Δ``, ``ε``, ``≥``, ``→``) and a Windows console RAISES on those
# rather than mangling them.  Twin: ``tests/test_console_encoding.py``.
import os as _o4os, sys as _o4sys                                    # noqa: E402
_o4sys.path.insert(0, _o4os.path.join(_o4os.path.dirname(_o4os.path.dirname(
    _o4os.path.abspath(__file__))), "src"))
import O4_Console_Encoding as _o4console                             # noqa: E402
_o4console.configure_console_streams()

import argparse
import itertools
import math
import os
import re
import sys
from collections import Counter, defaultdict
import dataclasses
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

R_EARTH = 6_378_137.0


# Import per-role grade limits from the auto_patch package (the
# single source of truth).  ``ROLE_GRADE_LIMITS`` maps role-tag to
# decimal grade (e.g. 0.015 for 1.5 %); a value of ``None`` means
# "skip the within-shape grade check for this role".  Roles
# missing from the dict fall back to ``max_grade`` (the function
# argument, default 1.5 %).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_SRC_DIR = os.path.join(os.path.dirname(_THIS_DIR), "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
# ``harness.law_support`` — THIS file's own law machinery since the v1 engine
# was retired (2026-09-17, seam S4 of RULINGS 2026-09-13aw; see that package's
# docstring).  tools/ is on sys.path for every caller that does `import
# check_grade`, but never rely on the caller for it.
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)
try:
    from auto_patch.config import (
        ROLE_GRADE_LIMITS,
        GRADE_VISIBILITY_BUFFER_M as _GRADE_VISIBILITY_BUFFER_M,
        ELEV_ROUNDING_NOISE_M,
        SLOPED_QUAD_ROUNDING_NOISE_M,
        ROUTE_FIELD_MODEL,
        ROUTE_FIELD_LOCAL_WINDOW_M,
        ROAD_FRONTAGE_TOL_M,
        DRAINAGE_SPINE_MIN_FALL_M as _DRAINAGE_SPINE_MIN_FALL_M,
        GAP_PAVEMENT_CONFORM_MARGIN_M as _GAP_CONFORM_MARGIN_M,
        SERVICE_ROAD_MAX_GRADE,
        TAXI_GRADE_BY_WIDTH,
        TAXI_GRADE_WIDTH_ROLES,
        TAXI_MAX_GRADE_NARROW,
        TAXI_MAX_TRANSVERSE_NARROW,
        SERVICE_ROAD_MAX_TRANSVERSE,
        taxi_grade_cap_for_letter,
        transverse_cap_for_longitudinal_cap as _transverse_cap_law,
        FAN_RAMP_LAW as _FAN_RAMP_LAW,
        fan_ramp_law_cap as _fan_ramp_law_cap,
        APRON_MAX_GRADE as _APRON_MAX_GRADE,
        APRON_EDGE_PORTION_MIN_WIDTH_RATIO as _APRON_EDGE_PORTION_RATIO,
    )
    from harness.law_support.roles import SHARED_VERTEX_TOL_M
except Exception:
    ROLE_GRADE_LIMITS: Dict[str, Optional[float]] = {}
    # Fallbacks (kept in sync with auto_patch.config/layout) so the standalone
    # validator still runs if the package import fails.
    SHARED_VERTEX_TOL_M = 0.5
    _GRADE_VISIBILITY_BUFFER_M = 1.0
    ELEV_ROUNDING_NOISE_M = 0.03
    SLOPED_QUAD_ROUNDING_NOISE_M = 0.1
    ROUTE_FIELD_MODEL = False
    ROUTE_FIELD_LOCAL_WINDOW_M = 80.0
    ROAD_FRONTAGE_TOL_M = 3.0
    _DRAINAGE_SPINE_MIN_FALL_M = 0.30
    _GAP_CONFORM_MARGIN_M = 10.0
    SERVICE_ROAD_MAX_GRADE = 0.10   # RULINGS 2026-10-07b (2)
    TAXI_GRADE_BY_WIDTH = True
    TAXI_GRADE_WIDTH_ROLES = frozenset({
        "primary_parallel", "secondary_parallel", "stub", "cross_connector",
    })
    TAXI_MAX_GRADE_NARROW = 0.030
    TAXI_MAX_TRANSVERSE_NARROW = 0.020
    SERVICE_ROAD_MAX_TRANSVERSE = 0.020
    _transverse_cap_law = None

    def taxi_grade_cap_for_letter(letter, *, enabled=None):
        on = TAXI_GRADE_BY_WIDTH if enabled is None else enabled
        if on and letter and str(letter).upper() in ("A", "B"):
            return 0.030
        return 0.015

    _FAN_RAMP_LAW = "fan_ramp"

    def _fan_ramp_law_cap(law_value):
        return 0.050 if law_value == _FAN_RAMP_LAW else None
    _APRON_MAX_GRADE = 0.01
    _APRON_EDGE_PORTION_RATIO = 1.5      # RULINGS 2026-09-04t-2

# ── THE GRADED-STRIP SEAM LAW (spec seam-continuity-v2 §1) ──────
# ONE home for the STRIP-seam constants and predicates:
# ``auto_patch.strip_seam_law``.  They used to live in this file only,
# so nothing in ``src/`` could read them and any generation-binding law
# would have had to copy them (docs/RULINGS.md, grade-law completeness:
# emitter and validator must be lockstep, never two copies).  The module
# is stdlib-only and cannot fail to import, so this one is NOT wrapped in
# the standalone fallback above — a law module that silently degrades to a
# second copy of its own numbers is the defect this move exists to end.
#
# VOCABULARY (binding for this lane): "strip seam" = the fabric tear
# between two ``graded_strip`` shapes; "TILE seam" = the graticule
# tile-cut corridor (``TILE_SEAM_*`` below).  A bare ``seam`` identifier
# is banned in new code.  The census row key ``seam::seam`` is
# deliberately NOT renamed (baseline continuity) and means STRIP seam.
from harness.law_support.strip_seam import (      # noqa: E402
    STRIP_SEAM_TEAR_RADIUS_M,
    STRIP_SEAM_TEAR_MIN_STEP_M,
    STRIP_SEAM_TEAR_MIN_GRADE,
    STRIP_SEAM_TEAR_MIN_DISTANCE_M,
    STRIP_SEAM_WALL_STRADDLE_TOL_M,
    STRIP_SEAM_ROLE,
    STRIP_SEAM_OPEN_GROUND_MIN_M,
    STRIP_SEAM_OPEN_GROUND_SAMPLES,
    STRIP_SEAM_GRADED_ROLES,
    STRIP_SEAM_OPEN_BOUNDARY_FLOOR_M,
    GradedDomain as _GradedDomain,
    WallFaces as _WallFaces,
    open_ground_between as _open_ground_between_law,
    point_in_ring as _point_in_ring,
    seam_pair_is_tear as _seam_pair_is_tear,
)

# §31 (2) / §29 (1) THE APPROACH CORRIDOR — the ONE derivation
# (``auto_patch_v2.law.approach_corridor``, owner RULINGS 2026-09-12al),
# the SAME class the engine's mouth gate reads through
# ``planar/structure_approach.FieldRegion``.  A second copy of a region is
# a second region: the harness and the engine must agree about where a
# pilot is looking, or one builds what the other calls invisible.
from auto_patch_v2.law.approach_corridor import (
    ApproachCorridor as _ApproachCorridor,
    RunwayViewBand as _RunwayViewBand)

# LAW GEOMETRY shared with the emitters (single source — never a second
# copy of a rule number here).  ``None`` when the package is unavailable:
# the checks that consume them then report nothing rather than guessing.
try:
    from harness.law_support.grade_law import (
        runway_axis_and_width as _runway_axis_and_width,
        runway_strip_wall_keepout_rings as _runway_strip_wall_keepout_rings,
        runway_strip_longitudinal_runs as _runway_strip_longitudinal_runs,
        runway_strip_max_longitudinal_slope as _runway_strip_long_slope,
        drainage_spine_parents as _drainage_spine_parents,
        DRAINAGE_SPINE_PARENT_ROLES as _DRAINAGE_SPINE_PARENT_ROLES,
        # F3c — THE GRADED HANDOFF on a disjoint interval.  One law, both
        # readers: the emitter composes its station interval from these two
        # and so does the dam reader below, so a station in a
        # disjoint-interval zone cannot be emitted against one number and
        # judged against another.
        drainage_spine_envelope as _drainage_spine_envelope,
        drainage_spine_parent_family as _drainage_spine_parent_family,
        drainage_spine_interval as _drainage_spine_interval,
        # ── phase B + the reg families: the law functions the emitters
        # bind through, read HERE verbatim so the census and the surface
        # cannot drift (grade-law completeness, lockstep half).
        strip_longitudinal_law as _strip_longitudinal_law,
        strip_longitudinal_breaches as _strip_longitudinal_breaches,
        # THE AIRSIDE RATE-OF-CHANGE LAW (owner ruling RULINGS
        # 2026-08-27 clause 2; spec ``airside-no-step-law-spec.md``
        # §1.2).  One constant, two readers — the strip family and this
        # one both resolve the aerodrome's vertical-curve rate through
        # ``grade_law``, never a private number here.
        airside_arc_rate_per_m as _airside_arc_rate_per_m,
        airside_rate_per_m_for as _airside_rate_per_m_for,
        resa_transverse_band as _resa_transverse_band,
        raoa_footprint_ring as _raoa_footprint_ring,
        raoa_applies as _raoa_applies,
        shoulder_transverse_envelope as _shoulder_transverse_envelope,
        shoulder_edge_dropoff_exempt as _shoulder_dropoff_exempt,
        transverse_surface_bounds as _transverse_surface_bounds,
        transverse_minimum_for_role as _transverse_minimum_for_role,
        transverse_minimum_binds as _transverse_minimum_binds,
        transverse_span_budget_m as _transverse_span_budget_law,
        # ── THE ROAD CROSS-SECTION LAW (owner RULINGS 2026-08-25g).
        # The ring-axis reader, the ≥45 ° classifier and the cap
        # resolver, read HERE verbatim: ``grade_graph.shape_constraints``
        # flags the solve's pairs with these same three, so the surface
        # we build and the surface we census cannot classify one pair two
        # ways.  ``ROAD_ROLES`` comes from the law too — a fourth
        # hand-written road-role list is the census-wrapper defect.
        long_axis_of_points as _long_axis_of_points,
        pair_is_transverse as _pair_is_transverse,
        road_cross_section_cap as _road_xsection_cap,
        drainage_minimum_grade as _drainage_minimum_grade,
        drainage_minimum_shortfall as _drainage_minimum_shortfall,
        _ADJACENT_APRON_ROLES as _LAW_DRAIN_MIN_APRON_ROLES,
        _DRAINAGE_MIN_GROUNDSIDE_ROLES as _LAW_DRAIN_MIN_GS_ROLES,
    )
    from auto_patch.config import (
        resolve_ruleset as _resolve_ruleset,
        DEFAULT_RULESET as _DEFAULT_RULESET,
        STRIP_PRECEDENCE_ENABLED as _STRIP_PRECEDENCE,
        # NEAR-MISS BUILDING FRONTAGE (cycle-5 item 6): the radius, the role
        # set and the budget the SOLVE prices its law edges with — read here
        # verbatim so the census twin and the surface cannot drift.
        BUILDING_FRONTAGE_NEAR_MISS_M as _BUILDING_FRONTAGE_NEAR_MISS_M,
        NEAR_MISS_FRONTAGE_SOFT_ROLES as _NEAR_MISS_FRONTAGE_SOFT_ROLES,
        near_miss_frontage_budget as _near_miss_frontage_budget,
        # THE TUNNEL-TRENCH DECLARED-STEP LAW (spec docs/specs/
        # tunnel-trench-law-and-basin-floor-spec.md §1): the declared
        # plate roles, the facility join tolerance and the emitter's own
        # floor-disagreement threshold — read HERE verbatim so the census
        # and the trench emitter judge one law.
        DECLARED_TERRAIN_PLATE_ROLES as _DECLARED_PLATE_ROLES,
        BASIN_DECLARED_FLOOR_MATCH_TOL_M as _BASIN_FLOOR_MATCH_TOL_M,
        BASIN_FLOOR_DISAGREEMENT_M as _BASIN_FLOOR_DISAGREEMENT_M,
        ROAD_CROSS_SECTION_LAW as _ROAD_XSECTION_LAW,
        ROAD_TRANSVERSE_AXIS_MIN_DEG as _ROAD_XSECTION_MIN_DEG,
    )
except Exception:
    # THE LAW IS UNREACHABLE ⇒ THE LAW DOES NOT RUN, and says so.  The
    # road cross-section has no standalone fallback ON PURPOSE: a second
    # copy of the classifier here is exactly the drift this lane's law
    # module exists to prevent, and a census that silently priced roads
    # against its own private 45 ° / 2 % would be the census-wrapper
    # defect in its usual costume.  Every soft-shape path this reaches
    # already imports ``auto_patch.grade_graph`` unconditionally, so a
    # frame that cannot import the law cannot census within-shape pairs
    # at all.
    _long_axis_of_points = None
    _pair_is_transverse = None
    _road_xsection_cap = None
    _ROAD_XSECTION_LAW = False
    _ROAD_XSECTION_MIN_DEG = 45.0
    _runway_axis_and_width = None
    _runway_strip_wall_keepout_rings = None
    _runway_strip_longitudinal_runs = None
    _runway_strip_long_slope = None
    _resolve_ruleset = None
    _DEFAULT_RULESET = "icao"
    _strip_longitudinal_law = None
    _strip_longitudinal_breaches = None
    _airside_arc_rate_per_m = None
    _airside_rate_per_m_for = None
    _resa_transverse_band = None
    _raoa_footprint_ring = None
    _raoa_applies = None
    _shoulder_transverse_envelope = None
    _shoulder_dropoff_exempt = None
    _transverse_surface_bounds = None
    _transverse_minimum_for_role = None
    _transverse_minimum_binds = None
    _transverse_span_budget_law = None
    _drainage_minimum_grade = None
    _drainage_minimum_shortfall = None
    _LAW_DRAIN_MIN_APRON_ROLES = frozenset()
    _LAW_DRAIN_MIN_GS_ROLES = frozenset()
    _STRIP_PRECEDENCE = False
    _BUILDING_FRONTAGE_NEAR_MISS_M = 0.0
    _NEAR_MISS_FRONTAGE_SOFT_ROLES = ()
    _near_miss_frontage_budget = None
    # No-engine fallback for the bare-patch CLI (the ``_GROUNDSIDE_ROLES``
    # pattern below); ``tests/test_harness.py`` twins the values.
    _DECLARED_PLATE_ROLES = frozenset({"tunnel_trench"})
    _BASIN_FLOOR_MATCH_TOL_M = 0.15
    _BASIN_FLOOR_DISAGREEMENT_M = 2.0
    _DRAINAGE_SPINE_PARENT_ROLES = frozenset({
        "runway", "runway_crossing", "primary_parallel",
        "secondary_parallel", "stub", "cross_connector", "junction",
        "apron",
    })
    # No law module ⇒ NO handoff: the dam reader falls back to its
    # pre-F3c geometric form rather than guessing an envelope.
    _drainage_spine_envelope = None
    _drainage_spine_parent_family = None
    _drainage_spine_interval = None

    def _drainage_spine_parents(candidates, max_parents=2):
        best = {}
        for d, key, payload in candidates:
            cur = best.get(key)
            if cur is None or d < cur[0]:
                best[key] = (float(d), key, payload)
        return sorted(best.values(), key=lambda r: (r[0], r[1]))[:max_parents]


# ── OSM parsing ─────────────────────────────────────────────────

_NODE_RE = re.compile(
    r"<node id='(-?\d+)'[^>]*lat='([^']+)'[^>]*lon='([^']+)'"
)
# A node carrying a per-node ``alt_abs`` tag (the backward-compatible
# replacement for the ``node_altitudes`` way tag): the opening <node ...>
# is NOT self-closing and is immediately followed by its alt_abs child.
_NODE_ALT_RE = re.compile(
    r"<node id='(-?\d+)'[^>]*?>\s*<tag k='alt_abs' v='([^']+)'", re.S
)
_WAY_RE = re.compile(r"<way id='(-?\d+)'[^>]*>(.*?)</way>", re.S)
_ND_RE = re.compile(r"<nd ref='(-?\d+)'")
_TAG_RE = re.compile(r"<tag k='([^']+)' v='([^']+)'")


from check_grade_lib.rows import Way  # noqa: E402,F401,I001


def _parse_osm(path: Path, feature_out: "Optional[Dict[str, List[Way]]]" = None
               ) -> Tuple[Dict[str, Tuple[float, float]], List[Way]]:
    """``(nodes, ways)`` — the pavement ways of the patch.

    ``feature_out`` (optional): a dict the OPEN BREAKLINE ways skipped
    below are collected into, keyed by their ``o4_feature`` value.  They
    are not pavement rings and must stay out of every ring-shaped check
    (see the skip comment), but they carry real emitted elevations that
    their OWN laws are checked against — the drainage-spine law reads
    ``feature_out["gap_drainage_spine"]``.  Passing the dict keeps that a
    SINGLE parse of the file rather than a second one."""
    txt = path.read_text()
    nodes: Dict[str, Tuple[float, float]] = {}
    for m in _NODE_RE.finditer(txt):
        nodes[m.group(1)] = (float(m.group(2)), float(m.group(3)))
    node_alt: Dict[str, float] = {}
    for m in _NODE_ALT_RE.finditer(txt):
        try:
            node_alt[m.group(1)] = float(m.group(2))
        except ValueError:
            pass
    ways: List[Way] = []
    for m in _WAY_RE.finditer(txt):
        wid = m.group(1)
        body = m.group(2)
        nids = _ND_RE.findall(body)
        if len(nids) < 3:
            continue
        tags = dict(_TAG_RE.findall(body))
        # Crown-spine breaklines (crown.py, user 2026-07-07) are OPEN
        # ways carrying the PRE-crown spine profile as per-node
        # ``alt_abs`` — mesh input only, not a pavement shape.  Grading
        # them as a '?'-role ring produced phantom 10 % pairs (the
        # closing pseudo-edge spans the whole spine).  The gap-fill
        # drainage spines (2026-07-09) and gap interior rings (ratified
        # 2026-07-11) are the same class: open constrained breakline
        # ways inside a gap face — their phantom closing pseudo-edge
        # cuts across the gap and minted artifact vertex-to-edge steps
        # against real interior nodes.
        if tags.get("o4_feature") in ("crown_spine",
                                      "gap_drainage_spine",
                                      "gap_interior_ring",
                                      "apron_lattice",
                                      "apron_spine_station",
                                      "structure_rim",
                                      "bank_foot"):
            if feature_out is not None:
                feature_out.setdefault(tags["o4_feature"], []).append(Way(
                    wid=wid, role=tags.get("role", ""),
                    ref=tags.get("ref", ""), aeroway=tags.get("aeroway", ""),
                    nids=nids,
                    elevs=_derive_per_vertex_elevations(nids, tags, node_alt),
                    tags=tags))
            continue
        elevs = _derive_per_vertex_elevations(nids, tags, node_alt)
        ways.append(Way(
            wid=wid,
            role=tags.get("role", ""),
            ref=tags.get("ref", ""),
            aeroway=tags.get("aeroway", ""),
            nids=nids,
            elevs=elevs,
            tags=tags,
        ))
    return nodes, ways


def _derive_per_vertex_elevations(nids: List[str], tags: Dict[str, str],
                                  node_alt: Optional[Dict[str, float]] = None
                                  ) -> List[Optional[float]]:
    """Decode the X-Plane patch elevation tags into a per-nid
    elevation list of the same length as ``nids`` (i.e. closed-ring
    length, last entry == first entry's elevation)."""
    n = len(nids)
    if "altitude_high" in tags and "altitude_low" in tags:
        try:
            ah = float(tags["altitude_high"])
            al = float(tags["altitude_low"])
        except ValueError:
            return [None] * n
        # X-Plane patch convention for a 4-corner rect way:
        # nids[0]=hi-left, [1]=lo-left, [2]=lo-right, [3]=hi-right,
        # [4]=closing repeat of [0].  Way[-2:] = [n3, n0] is the
        # HIGH short edge; way[1:3] = [n1, n2] is the LOW short
        # edge.  See O4_Vector_Map.include_patches() for the parser.
        # altitude_high/low ways are COMPLEX upstream (cplx_way=True):
        # the per-node alt_abs override does NOT apply to them.
        if n == 5:
            return [ah, al, al, ah, ah]
        # Rectangles with insertions along the long edges are
        # unsupported by X-Plane's altitude_high/low parser
        # (it expects exactly 5 nodes); flag as unknown.
        return [None] * n
    # Non-complex ways: start from the way-level altitude form, then apply
    # the per-node ``alt_abs`` override exactly as O4_Vector_Map.include_
    # patches() does (it overrides alti_way[i] for every node carrying the
    # tag).  The legacy ``node_altitudes`` way tag is handled the same way
    # so old and new patches validate identically.
    base: List[Optional[float]]
    if "node_altitudes" in tags:
        try:
            vals = [float(x) for x in tags["node_altitudes"].split(",")]
        except ValueError:
            vals = []
        base = [float(v) for v in vals] if len(vals) == n else [None] * n
    elif "altitude" in tags:
        try:
            base = [float(tags["altitude"])] * n
        except ValueError:
            base = [None] * n
    else:
        base = [None] * n
    if node_alt:
        for i, nid in enumerate(nids):
            if nid in node_alt:
                base[i] = node_alt[nid]
    return base


# ── Coordinate space ────────────────────────────────────────────

def _ll_to_m_factory(nodes: Dict[str, Tuple[float, float]],
                     anchor: "Optional[Tuple[float, float]]" = None):
    """Equirectangular lat/lon→meter factory.

    ``anchor`` (lat, lon): use the BUILDER's projection anchor (from the axes
    sidecar) instead of the mean of nodes — the two frames differ in x-scale
    via ``cos(lat0)``, millimetres over a chord, enough to flip epsilon
    contact predicates (the crossing-skip rule) and make the validator read
    the law differently from the solver.

    PASS ONE (issue #215).  The mean-of-nodes fallback is
    POPULATION-DEPENDENT: a vertex added or removed anywhere moves
    ``lat0``, and because x is scaled by ``cos(lat0)`` that RESCALES
    every projected x — so a length derived in this frame drifts with
    the patch's node multiset (measured: 15 m over a 3600 m runway), and
    across ``config.runway_code_number``'s steps that changes which LAW
    a strip is judged under.  A census verdict may depend only on the
    geometry it judges and the sidecar law context, so every census
    caller takes its anchor from :func:`sidecar_anchor`, which is
    population-independent by construction.  The fallback remains for
    the bare, context-free frame only, and is named
    :data:`FRAME_MEAN_OF_NODES` wherever it is reported.

    Same formula and R_EARTH as ``auto_patch.layout._projection``, so
    with the anchor the frames are identical to float precision."""
    if anchor is not None:
        lat0, lon0 = float(anchor[0]), float(anchor[1])
    elif nodes:
        lats = [v[0] for v in nodes.values()]
        lons = [v[1] for v in nodes.values()]
        lat0 = sum(lats) / len(lats)
        lon0 = sum(lons) / len(lons)
    else:
        return lambda lat, lon: (0.0, 0.0)
    cos0 = math.cos(math.radians(lat0))

    def _f(lat: float, lon: float) -> Tuple[float, float]:
        x = math.radians(lon - lon0) * R_EARTH * cos0
        y = math.radians(lat - lat0) * R_EARTH
        return x, y

    def _inv(x: float, y: float) -> Tuple[float, float]:
        """The same frame, backwards — for a reader that works in METRES
        and must still say WHERE its row is (owner RULINGS 2026-09-12aj
        (a): the three rate readers built rows with no lat/lon, so every
        one of them printed the ring CENTROID; 36 rows on LEMD's apron
        ``pav12`` printed one coordinate 560 m from the wall they found)."""
        return (lat0 + math.degrees(y / R_EARTH),
                lon0 + math.degrees(x / (R_EARTH * cos0)))

    _f.inverse = _inv
    return _f



def _engine_metric(ll_to_m):
    """``(to_m, to_census)`` — :func:`auto_patch_v2.verify.frame.
    metric_frame` (THE ENGINE'S transverse-Mercator metric) centred at
    this frame's origin, and the map taking one of its points back to
    ``ll_to_m``'s frame: a node exactly, another point through lat/lon.

    A family whose bound is a function of PLAN DISTANCE reads in this
    metric (lane rwyzone15c, RULINGS 2026-10-15h: the census frame is a
    spherical equirectangular, off the ellipsoid by 0.1-0.7 %; CYXY's
    runway-end chord rows sat exactly at the generator's bound at the
    engine's 128.34 m and read as breaches at the census's 128.17 m).
    Its rows' points go back through ``to_census`` so every join on the
    census frame (the senior-role stamp, the relaxed rows) is unchanged.
    A frame with no inverse (no nodes) is returned as it is.

    EVERY FAMILY reads here since #772: ``run_checks`` wraps its frame
    once and maps every row back at the end
    (:func:`_rows_to_census_frame`).  The metric carries ``inverse`` (its
    own ``to_ll``, for the row-site stamp) and ``census_frame`` (the
    frame it wraps), so a family wrapping it again gets it back as it is.
    The frame's origin maps to the origin exactly: the sidecar-declared
    families mint at ``(0, 0)`` (no site), and stay there."""
    if getattr(ll_to_m, "census_frame", None) is not None:
        return ll_to_m, (lambda pt: pt)
    inv = getattr(ll_to_m, "inverse", None)
    if inv is None:
        return ll_to_m, (lambda pt: pt)
    from auto_patch_v2.verify.frame import metric_frame
    fwd, to_ll = metric_frame(*inv(0.0, 0.0))
    memo: Dict[Tuple[float, float], Tuple[float, float]] = {}
    census: Dict[Tuple[float, float], Tuple[float, float]] = {}

    def to_m(lat: float, lon: float) -> Tuple[float, float]:
        got = memo.get((lat, lon))
        if got is None:
            got = fwd(lat, lon)
            if not (math.isfinite(got[0]) and math.isfinite(got[1])):
                # not a coordinate of this airport — the "metre pair read
                # as lat/lon" probe of the senior-role and relaxed-row
                # joins: a finite point that lands nowhere, as before
                return ll_to_m(lat, lon)
            memo[(lat, lon)] = got
            census[got] = ll_to_m(lat, lon)
        return got

    def to_census(pt):
        got = census.get(pt)
        if got is not None:
            return got
        if float(pt[0]) == 0.0 and float(pt[1]) == 0.0:
            return (0.0, 0.0)
        return ll_to_m(*to_ll(*pt))
    to_m.inverse = to_ll
    to_m.census_frame = ll_to_m
    return to_m, to_census


def _rows_to_census_frame(row_lists, to_census) -> int:
    """Map every row's two points from the engine metric back to the
    census frame (#772), each row once however many lists carry it, so
    ``site_m``, ``--sites`` clustering and the cockpit ranges read the
    frame they always did.  A row whose points are LAT/LON
    (``points_ll``: the published-edge family) is left as it is.
    Returns the number of rows mapped."""
    seen: set = set()
    n = 0
    for rows in row_lists:
        if not isinstance(rows, (list, tuple)):
            continue
        for r in rows:
            if id(r) in seen or getattr(r, "points_ll", False):
                continue
            for first, second in ROW_POINT_KEYS:
                a = getattr(r, first, None)
                if a is None:
                    continue
                seen.add(id(r))
                b = getattr(r, second, None)
                setattr(r, first, to_census(a))
                if b is not None:
                    setattr(r, second, to_census(b))
                n += 1
                break
    return n

from check_grade_lib.context import (  # noqa: E402,F401,I001
    _frame_datum_points,
    _sidecar_frame_datum,
    FRAME_BUILDER_ANCHOR,
    FRAME_MEAN_OF_NODES,
    FRAME_SIDECAR_DATUM,
    sidecar_anchor,
    SIDECAR_ANCHOR_KEY,
    SIDECAR_FRAME_DATUM_KEYS,
    sidecar_frame_name,
)


def sidecar_metre_frame(path, feature_out=None):
    """``(nodes, ways, anchor, frame_name, sidecar)`` for one emitted
    patch — THE single sidecar FRAME reader the measurement tools share
    (``tools/role_overlap_read.py``, ``tools/lattice_overlap_read.py``).

    ``feature_out``: the dict :func:`_parse_osm` collects the ROLE-LESS
    feature ways into, so a reader that needs them stays ONE parse.

    The sidecar is REQUIRED (no sidecar, no census context — a
    context-free read is a different measurement, memory
    ``check-grade-needs-law-true-frame``); the anchor is used WHEN THE
    PATCH CARRIES ONE and otherwise the frame is this module's own
    fallback, the MEAN OF NODES — the frame the census and every pytest
    fixture read the same patch in.  ``frame_name`` is
    :data:`FRAME_BUILDER_ANCHOR`, :data:`FRAME_SIDECAR_DATUM` or
    :data:`FRAME_MEAN_OF_NODES` (:func:`sidecar_frame_name`), for the
    report — the middle one is the population-independent origin issue
    #215 added for the patches v2 declares no ``anchor`` on.  A patch
    that declares no anchor AND has no nodes to derive
    one from is REFUSED naming its sidecar: the factory would hand back a
    frame about (0, 0), in which every metre reads 0.0 and looks lawful.
    """
    import json as _json
    p = Path(path)
    side_path = Path(str(p) + ".axes.json")
    if not side_path.exists():
        raise SystemExit(
            f"REFUSING: {p} has no .axes.json sidecar — without the census "
            f"context there is no metre frame to measure in, and a guessed "
            f"one is a different projection.")
    nodes, ways = _parse_osm(p, feature_out)
    sidecar = _json.loads(side_path.read_text())
    anchor = sidecar_anchor(sidecar)
    if anchor is None and not nodes:
        raise SystemExit(
            f"REFUSING: {side_path} declares no "
            f"{SIDECAR_ANCHOR_KEY!r} and {p} has no nodes to take the "
            f"mean of — there is no metre frame to measure in.")
    return (nodes, ways, anchor, sidecar_frame_name(sidecar), sidecar)


# ── Vertex / edge tables ────────────────────────────────────────

@dataclass
class Vertex:
    way_idx: int
    nid: str
    x: float
    y: float
    elev: Optional[float]


@dataclass
class Edge:
    way_idx: int
    a: Tuple[float, float]
    b: Tuple[float, float]
    ea: float
    eb: float


def _build_vertex_edge_tables(
    nodes: Dict[str, Tuple[float, float]],
    ways: List[Way],
    ll_to_m,
) -> Tuple[List[Vertex], List[Edge]]:
    vertices: List[Vertex] = []
    edges: List[Edge] = []
    for way_idx, w in enumerate(ways):
        # Vertices (skip the closing repeat to avoid double-counting).
        for k, nid in enumerate(w.nids[:-1] if len(w.nids) > 1
                                and w.nids[0] == w.nids[-1]
                                else w.nids):
            if nid not in nodes:
                continue
            lat, lon = nodes[nid]
            x, y = ll_to_m(lat, lon)
            vertices.append(Vertex(
                way_idx=way_idx, nid=nid, x=x, y=y, elev=w.elevs[k]))
        # Edges (use the closed ring so the last edge wraps).
        ring = w.nids
        if len(ring) >= 2 and ring[0] != ring[-1]:
            ring = ring + [ring[0]]
        for k in range(len(ring) - 1):
            a_nid = ring[k]
            b_nid = ring[k + 1]
            if a_nid not in nodes or b_nid not in nodes:
                continue
            a_xy = ll_to_m(*nodes[a_nid])
            b_xy = ll_to_m(*nodes[b_nid])
            ea = w.elevs[k] if k < len(w.elevs) else None
            eb = (w.elevs[k + 1] if (k + 1) < len(w.elevs)
                  else w.elevs[0])
            if ea is None or eb is None:
                continue
            edges.append(Edge(
                way_idx=way_idx, a=a_xy, b=b_xy, ea=ea, eb=eb))
    return vertices, edges


# ── Spatial bucketing ───────────────────────────────────────────

def _bucket_vertices(vertices: List[Vertex], cell_m: float
                     ) -> Dict[Tuple[int, int], List[int]]:
    out: Dict[Tuple[int, int], List[int]] = defaultdict(list)
    for i, v in enumerate(vertices):
        out[(int(math.floor(v.x / cell_m)),
             int(math.floor(v.y / cell_m)))].append(i)
    return out


def _bucket_edges(edges: List[Edge], cell_m: float
                  ) -> Dict[Tuple[int, int], List[int]]:
    """Bucket each edge into every cell its bounding box touches
    (inflated by 1 cell so a query within any neighbour cell finds
    it)."""
    out: Dict[Tuple[int, int], List[int]] = defaultdict(list)
    for i, e in enumerate(edges):
        x_lo = min(e.a[0], e.b[0])
        x_hi = max(e.a[0], e.b[0])
        y_lo = min(e.a[1], e.b[1])
        y_hi = max(e.a[1], e.b[1])
        cx_lo = int(math.floor(x_lo / cell_m))
        cx_hi = int(math.floor(x_hi / cell_m))
        cy_lo = int(math.floor(y_lo / cell_m))
        cy_hi = int(math.floor(y_hi / cell_m))
        for cx in range(cx_lo, cx_hi + 1):
            for cy in range(cy_lo, cy_hi + 1):
                out[(cx, cy)].append(i)
    return out


# ── Checks ──────────────────────────────────────────────────────

from check_grade_lib.rows import Violation  # noqa: E402,F401,I001


@dataclass
class EdgeStep:
    step_m: float
    distance_m: float
    way_v: Way
    way_e: Way
    vert_pt: Tuple[float, float]
    proj_pt: Tuple[float, float]
    elev_v: float
    elev_proj: float
    lat: Optional[float] = None
    lon: Optional[float] = None
    out_of_scope: Optional[str] = None
    #: the faces on each side (12aj (c)) — see ``Violation.role_a``
    role_a: Optional[str] = None
    role_b: Optional[str] = None


# ELEV_ROUNDING_NOISE_M now imported from auto_patch.config (single source of
# truth shared with the runtime audit) — see the import block above.


# X-Plane tile seams run along integer latitude / longitude lines.
# auto_patch handles them in two passes:
#
#   1. ``seam_anchors`` inserts vertices on each integer line that
#      crosses the airport and HARD-anchors them to ``dem.alt_strict``
#      — the terrain mesh in the neighbour tile pins the same points
#      to DEM, so they must agree or the patch tears at the boundary.
#   2. ``tile_cut`` later subtracts a ``half_width_m`` strip
#      (default 5 m each side, 10 m total) at every integer line.
#      The pre-cut seam vertex at the integer line is removed; the
#      resulting polygon gets new boundary vertices on the airport
#      side of the strip, exactly ``half_width_m`` away from the
#      integer line.  Those new vertices inherit altitudes by
#      resampling (nearest-neighbour or slope-projected) from the
#      pre-cut DEM-anchored ring — so they're effectively DEM-pinned
#      too, even though they no longer carry the seam tag.
#
# Both classes of vertex are immovable from the solver's POV: their
# altitudes are dictated by the DEM at the tile boundary, and the
# adjacent-tile patch + terrain mesh must agree exactly.  Within-
# shape grade between any pair touching one of these vertices is a
# function of DEM noise at the tile edge, not of solver feasibility,
# so we skip those pairs (and any triangle that touches one).
#
# Cross-shape proximity and edge/mid-edge step checks naturally
# still pass because both adjacent shapes sample the same DEM at
# the same XY, so the tile-edge vertex altitudes agree across
# shapes.
#
# Detection is geometric: a vertex is on the tile seam iff its lat
# OR its lon is within ``TILE_SEAM_LL_TOL_DEG`` of an integer value.
# The tolerance (1e-4 °, ~11 m) covers the 5-m offset of post-cut
# boundary vertices plus slack for projection round-trip drift.
TILE_SEAM_LL_TOL_DEG = 1e-4

# SEAM TERRAIN-MATCHING ZONE (user 2026-06-20): at a tile boundary the
# pavement must MATCH the neighbour tile's terrain mesh (so X-Plane bridges the
# gap without a cliff), so it follows the DEM from the seam inward — not the
# designed flat/compliant surface.  The within-shape grade cap and the
# runway-anchored route-band law both assume a designed surface, so they YIELD
# inside this zone.  Only shapes that actually reach a seam (a real integer-line
# crossing) get the zone; single-tile airports are unaffected.  The width
# covers the cross-seam sliver where terrain controls (SPLP descends ~4 m to
# the seam over a few hundred metres).  NOT special-cased per airport.
TILE_SEAM_ZONE_M = 400.0
_M_PER_DEG_LAT = 110540.0


def _seam_lines(nodes: Dict[str, Tuple[float, float]]) -> Tuple[set, set]:
    """Integer lat / lon values that an exact seam vertex sits on — i.e. the
    tile boundaries the airport actually CROSSES (a real seam, not just being
    near a tile edge)."""
    seam_lats: set = set()
    seam_lons: set = set()
    for (lat, lon) in nodes.values():
        if abs(lat - round(lat)) <= TILE_SEAM_LL_TOL_DEG:
            seam_lats.add(round(lat))
        if abs(lon - round(lon)) <= TILE_SEAM_LL_TOL_DEG:
            seam_lons.add(round(lon))
    return seam_lats, seam_lons


def _seam_nids_from_pins(nodes: Dict[str, Tuple[float, float]],
                         seam_pins_ll: list) -> set:
    """Nids coincident (≤ ``SHARED_VERTEX_TOL_M``) with a sidecar seam-PIN
    vertex — the exact DEM-pinned anchors the solver graded to.  Replaces
    the 400 m zone of :func:`_seam_nids` when the sidecar carries pins."""
    if not seam_pins_ll:
        return set()
    out: set = set()
    for nid, (lat, lon) in nodes.items():
        mlon = _M_PER_DEG_LAT * max(0.05, math.cos(math.radians(lat)))
        for pin in seam_pins_ll:
            # §38 (1): a pin is ``[lat, lon]`` (pre-13ah) or
            # ``[lat, lon, dem_z]`` — both read here by position
            pla, plo = float(pin[0]), float(pin[1])
            d_lat = abs(lat - pla) * _M_PER_DEG_LAT
            if d_lat > SHARED_VERTEX_TOL_M:
                continue
            if math.hypot(d_lat, abs(lon - plo) * mlon) \
                    <= SHARED_VERTEX_TOL_M:
                out.add(nid)
                break
    return out


def _field_by_nid(nodes: Dict[str, Tuple[float, float]],
                  rows_ll: list) -> Dict[str, float]:
    """ONE reader for every published PER-VERTEX SCALAR FIELD in the
    sidecar (``[[lat, lon, value], …]``): map each nid to the value of the
    field node it is coincident with (≤ ``SHARED_VERTEX_TOL_M``).  Two
    fields use it — ``crown_drops`` (the designed runway crown, part 30)
    and ``pad_relief`` (the pad's per-vertex relief target, owner RULINGS
    2026-09-11j/11l (2)).  Empty/None ⇒ the empty map, which leaves every
    reader byte-identical to its pre-field behaviour (an older patch)."""
    crown_drops_ll = rows_ll
    if not crown_drops_ll:
        return {}
    # coarse lat/lon grid (~SHARED_VERTEX_TOL_M cells) for O(1) lookups.
    # ONE cell size for build AND lookup (reference latitude): a per-point
    # cos(lat) cell size shifts the integer cell index by whole cells at
    # large |lon| (~14.6 M cells at lon −135), silently missing matches.
    ref_lat = crown_drops_ll[0][0]
    cell_lat = SHARED_VERTEX_TOL_M / _M_PER_DEG_LAT
    mlon_ref = _M_PER_DEG_LAT * max(0.05, math.cos(math.radians(ref_lat)))
    cell_lon = SHARED_VERTEX_TOL_M / mlon_ref
    grid: Dict[Tuple[int, int], list] = defaultdict(list)
    for (pla, plo, drop) in crown_drops_ll:
        grid[(int(pla // cell_lat), int(plo // cell_lon))].append(
            (pla, plo, float(drop)))
    out: Dict[str, float] = {}
    for nid, (lat, lon) in nodes.items():
        mlon = _M_PER_DEG_LAT * max(0.05, math.cos(math.radians(lat)))
        gx, gy = int(lat // cell_lat), int(lon // cell_lon)
        best = None
        for ox in (-1, 0, 1):
            for oy in (-1, 0, 1):
                for (pla, plo, drop) in grid.get((gx + ox, gy + oy), ()):
                    d = math.hypot((lat - pla) * _M_PER_DEG_LAT,
                                   (lon - plo) * mlon)
                    if d <= SHARED_VERTEX_TOL_M and (best is None
                                                     or d < best[0]):
                        best = (d, drop)
        if best is not None:
            out[nid] = best[1]
    return out


def _crown_drops_by_nid(nodes: Dict[str, Tuple[float, float]],
                        crown_drops_ll: list) -> Dict[str, float]:
    """The solver's designed crown drop per nid (sidecar ``crown_drops``)."""
    return _field_by_nid(nodes, crown_drops_ll)


def _pad_relief_by_nid(nodes: Dict[str, Tuple[float, float]],
                       pad_relief_ll: list) -> Dict[str, float]:
    """THE PAD'S RELIEF TARGET per nid (owner RULINGS 2026-09-11j; spec
    §11a (2)/(4); sidecar ``pad_relief``): metres the emitted terrain
    stands ABOVE the pad's own LEVEL, because the body over it has feet
    authored at different ``y`` and X-Plane drapes the whole body at one
    anchor.

    THE PAD IS STILL ONE PAD WITH ONE LEVEL, and its flatness is read on
    THAT LEVEL PLANE — the offsets subtracted — which is how the solve
    priced it (``auto_patch_v2.constraints.pad_relief``, ``Diff.rel``) and
    how the in-build verify reads it (``auto_patch_v2.verify.pads.
    relief_offsets`` / ``pad_flat``).  Without this key the census would
    report every relief pad as within-shape and plane-gradient rows the
    law never asked it to make flat.  A patch with no key reads exactly as
    before (11l (2))."""
    return _field_by_nid(nodes, pad_relief_ll)


def _pair_field_by_nids(nodes: Dict[str, Tuple[float, float]],
                        pairs_ll: list) -> Dict[tuple, float]:
    """``[[lat, lon], [lat, lon], value]`` records joined to node ids by
    rounded lat/lon (7 dp, like every per-vertex field): ``(min nid, max
    nid) -> value``.  A record naming a node the patch lacks is dropped."""
    out: Dict[tuple, float] = {}
    if not pairs_ll:
        return out
    idx = {(round(la, 7), round(lo, 7)): nid for nid, (la, lo) in nodes.items()}
    for rec in pairs_ll:
        try:
            (la, lo), (lb, lob), val = rec[0], rec[1], float(rec[2])
        except (TypeError, IndexError, ValueError):
            continue
        na = idx.get((round(float(la), 7), round(float(lo), 7)))
        nb = idx.get((round(float(lb), 7), round(float(lob), 7)))
        if na is not None and nb is not None and na != nb:
            out[(min(na, nb), max(na, nb))] = val
    return out


def _road_frame_by_nid(nodes: Dict[str, Tuple[float, float]],
                       road_route_frame_ll: list) -> Dict[str, tuple]:
    """§37 (7) THE ROAD'S ROUTE FRAME per nid (owner RULINGS 2026-09-13av;
    sidecar ``road_route_frame``): ``nid -> (route id, station s, signed
    lateral t)``, joined by rounded lat/lon like every other per-vertex
    field.

    LAW INPUT.  A road PAIR is priced along the ROUTE — the road's own
    centreline — and never across the plan chord, so a census without this
    key judges a law the build never ran under: it read a switchback's two
    branches (45.6 m apart in plan, 279.9 m along the road at KCLT
    ``dsf:pol51``) as one 8 % pair and a 161 m diagonal as a 2 %
    cross-section.  A patch with no key reads exactly as before."""
    out: Dict[str, tuple] = {}
    if not road_route_frame_ll:
        return out
    idx = {(round(la, 7), round(lo, 7)): nid for nid, (la, lo) in nodes.items()}
    for rec in road_route_frame_ll:
        try:
            la, lo, route, st, t = rec[0], rec[1], rec[2], rec[3], rec[4]
        except (TypeError, IndexError, ValueError):
            continue
        nid = idx.get((round(float(la), 7), round(float(lo), 7)))
        if nid is not None:
            # 27f (Q186): the sixth field names the public road — the
            # engine's junction-mouth reading (``road_pair_reading``)
            way = (str(rec[5]) or None) if len(rec) > 5 else None
            out[nid] = (int(route), float(st), float(t), way)
    return out


#: the engine's §37 (7) reader, imported on first use
_ROAD_PAIR_READER: list = []


def _road_pair_reading_v2(cap_l: float, cap_t: float, fa, fb, chord=None):
    """THE ONE §37 (7) READING, imported from the engine
    (``auto_patch_v2.constraints.roads.road_pair_reading``) so the census
    pairs EXACTLY as the generator does — never re-spelled here (the
    census-wrapper precedent).  Falls back to the chord law (``"no_frame"``)
    when the engine is not importable."""
    got = _ROAD_PAIR_READER
    if not got:
        # resolved ONCE per run: a road ring asks for every pair (#2008)
        try:
            for _p in (str(Path(__file__).resolve().parents[1] / "src"),):
                if _p not in sys.path:
                    sys.path.insert(0, _p)
            from auto_patch_v2.constraints.roads import (one_ribbon_m,
                                                         road_pair_reading)
        except Exception:                               # pragma: no cover
            return "no_frame"
        got.extend((one_ribbon_m, road_pair_reading))
    one_ribbon_m, road_pair_reading = got
    # §37 (10) (2) (RULINGS 2026-09-13cs item 4): the ONE-RIBBON width is
    # the law's own key, read through the engine's accessor so the census
    # and the generator price one number.
    return road_pair_reading(cap_l, cap_t, _ROAD_XSECTION_MIN_DEG, fa, fb,
                             chord, one_ribbon_m())


def _crown_centerline_nids(nodes: Dict[str, Tuple[float, float]],
                           crown_centerline_ll: list) -> set:
    """The nids coincident (≤ ``SHARED_VERTEX_TOL_M``) with a CROWN-CENTERLINE
    vertex the interior runway cross-edge crown inserted (axes sidecar
    ``crown_centerline``, ``[[lat, lon], …]``).  Such a node lies ON the
    runway ridge, so its longitudinal grade is governed by the SPINE PROFILE
    check and its lateral crown is sub-cap by design — the within-shape
    flat-cap all-pairs plane law skips any runway pair touching one (a
    cross-station diagonal to it would conflate the two).  Empty/None ⇒ no
    skips (uncrowned / old patches)."""
    if not crown_centerline_ll:
        return set()
    ref_lat = crown_centerline_ll[0][0]
    cell_lat = SHARED_VERTEX_TOL_M / _M_PER_DEG_LAT
    mlon_ref = _M_PER_DEG_LAT * max(0.05, math.cos(math.radians(ref_lat)))
    cell_lon = SHARED_VERTEX_TOL_M / mlon_ref
    grid: Dict[Tuple[int, int], list] = defaultdict(list)
    for (pla, plo) in crown_centerline_ll:
        grid[(int(pla // cell_lat), int(plo // cell_lon))].append((pla, plo))
    out: set = set()
    for nid, (lat, lon) in nodes.items():
        mlon = _M_PER_DEG_LAT * max(0.05, math.cos(math.radians(lat)))
        gx, gy = int(lat // cell_lat), int(lon // cell_lon)
        for ox in (-1, 0, 1):
            for oy in (-1, 0, 1):
                for (pla, plo) in grid.get((gx + ox, gy + oy), ()):
                    d = math.hypot((lat - pla) * _M_PER_DEG_LAT,
                                   (lon - plo) * mlon)
                    if d <= SHARED_VERTEX_TOL_M:
                        out.add(nid)
                        break
    return out


def _seam_nids(nodes: Dict[str, Tuple[float, float]]) -> set:
    """Set of nids in the seam terrain-matching zone: within ``TILE_SEAM_ZONE_M``
    of a tile boundary the airport CROSSES (lat/lon line carrying an exact seam
    vertex).  Empty for single-tile airports → no exemption (byte-identical)."""
    seam_lats, seam_lons = _seam_lines(nodes)
    if not seam_lats and not seam_lons:
        return set()
    out: set = set()
    for nid, (lat, lon) in nodes.items():
        d = float("inf")
        for sl in seam_lats:
            d = min(d, abs(lat - sl) * _M_PER_DEG_LAT)
        if seam_lons:
            mlon = _M_PER_DEG_LAT * max(0.05, math.cos(math.radians(lat)))
            for sl in seam_lons:
                d = min(d, abs(lon - sl) * mlon)
        if d <= TILE_SEAM_ZONE_M:
            out.add(nid)
    return out


def _check_plane_gradient(ways: List[Way],
                          nodes: Dict[str, Tuple[float, float]],
                          ll_to_m,
                          max_grade: float,
                          seam_nids: Optional[set] = None,
                          crown_by_nid: Optional[Dict[str, float]] = None,
                          pad_relief_by_nid: Optional[Dict[str, float]] = None,
                          ) -> List[Violation]:
    """For each 3-vertex polygon (a triangle, which X-Plane renders
    as a planar surface), compute the plane's elevation gradient
    and flag if its magnitude exceeds ``max_grade``.

    A triangle can pass every vertex-PAIR grade check yet still
    have a steep perpendicular gradient: for (A=20, B=19, C=19.5)
    placed with A 300 m from B (edge grades ~0.3 %), the plane's
    gradient perpendicular to BC may be several %.  This shows up
    as a visible slope inside the triangle even though no vertex
    pair is "too steep".

    Triangles that touch any seam vertex are skipped — their plane
    is dictated by DEM-pinned corners the solver cannot move.

    SPINE CROWN (part 30): ``crown_by_nid`` is the solver's designed
    crown-drop field (sidecar ``crown_drops`` → ``_crown_drops_by_nid``).
    The plane is evaluated in UNCROWNED space ``z' = z + crown_drop`` —
    the SAME space the solver grades in (``grade_law`` crown block) and
    the within-shape pair check re-centres to via
    ``grade_law.crown_pair_offset``.  Without the lift this check was
    the one crown-blind reader of the three (solver / within-pair /
    plane): a lawful crowned triangle spanning a ridge node and dropped
    edge nodes false-flagged whenever the raw resultant tilt
    (longitudinal grade ⊕ transverse crown) exceeded the cap — SPJC
    junction #141 read 2.30 % raw vs 1.10 % designed.  Since every
    crown rate ≤ every transverse cap, the lift can only remove the
    designed-crown component — a genuinely over-cap surface still
    flags — and an empty field (uncrowned / old patches) leaves
    ``z' = z``, byte-identical to the unlifted check.
    """
    seam_nids = seam_nids or set()
    crown_by_nid = crown_by_nid or {}
    # THE PAD'S RELIEF TARGET (owner RULINGS 2026-09-11j / 11l (2)): the
    # plane is read on the pad's own LEVEL PLANE, ``z' = z - offset`` —
    # the same subtraction ``verify/pads._pad_points`` makes.  An empty
    # field leaves ``z' = z``, byte-identical to the pre-11l reading.
    pad_relief_by_nid = pad_relief_by_nid or {}
    out: List[Violation] = []
    for w in ways:
        grade_cap = _role_grade_limit(w, max_grade)
        if grade_cap is None:
            continue
        # Pre-screen ring nids — skip the whole triangle if any
        # vertex lies on the tile seam.
        ring_nids = (w.nids[:-1] if (len(w.nids) > 1
                     and w.nids[0] == w.nids[-1])
                     else w.nids)
        if any(nid in seam_nids for nid in ring_nids):
            continue
        pts: List[Tuple[float, float, float]] = []
        drops: List[Optional[float]] = []
        for k, nid in enumerate(ring_nids):
            if nid not in nodes:
                continue
            lat, lon = nodes[nid]
            x, y = ll_to_m(lat, lon)
            e = w.elevs[k]
            if e is None:
                continue
            e -= pad_relief_by_nid.get(nid, 0.0)
            pts.append((x, y, e))
            # ``None`` = UNDECLARED, and an undeclared node is UNKNOWN, NOT
            # ON THE RIDGE (``grade_law.crown_pair_offset_interval``).
            drops.append(crown_by_nid.get(nid))
        if len(pts) != 3:
            continue  # only check triangles
        reading = plane_reading(pts, drops, grade_cap,
                                ELEV_ROUNDING_NOISE_M, PLANE_FIT_QUANTUM_M)
        if reading is None:
            continue
        grad, dist_along_grad, de_along_grad, lo_pt, hi_pt, lo_z, hi_z = reading
        out.append(Violation(
            grade_pct=grad * 100,
            excess_pct=(grad - grade_cap) * 100,
            distance_m=dist_along_grad if dist_along_grad > 0.5
                       else 1.0,
            de_m=de_along_grad,
            way_a=w, way_b=w,
            pt_a=(lo_pt[0], lo_pt[1]),
            pt_b=(hi_pt[0], hi_pt[1]),
            elev_a=lo_z, elev_b=hi_z))
    return out


#: THE EMITTED ELEVATION QUANTUM — ``alt_abs`` is written at 0.01 m, so
#: every emitted vertex sits within half of this of its solved value.
PLANE_FIT_QUANTUM_M = 0.01


def plane_fit_noise(pts) -> float:
    """THE PLANE-FIT ROUNDING ENVELOPE, as a GRADIENT (a fraction).

    A plane fitted through three vertices each rounded by up to ``q/2``
    has its gradient perturbed by up to ``(q/2) · Σ_i 1/h_i`` where
    ``h_i`` is vertex ``i``'s altitude onto the opposite edge (the
    barycentric coordinate's gradient magnitude).  For a well-shaped
    triangle that is a fraction of a millimetre per metre; for an
    identity-spacing SLIVER (a vertex within 0.5 m of the opposite edge)
    it is a grade by itself — measured 2026-09-04 on v2's patches: 12 of
    15 ``plane_gradient`` rows across SPJC/OTHH/LEMD were slivers 0.04–0.5 m
    high whose SOLVED plane sat at or under the cap (0.82–1.50 %) and
    whose EMITTED plane read 1.24–4.47 % — the 0.01 m quantum on a
    sub-metre height.  A flat elevation noise cannot price that (it is a
    swing, not a tilt), so the envelope scales with the fit's own
    conditioning.  ``0.0`` for a degenerate triangle (caller skips)."""
    (x1, y1, _z1), (x2, y2, _z2), (x3, y3, _z3) = pts
    area2 = abs((x2 - x1) * (y3 - y1) - (x3 - x1) * (y2 - y1))
    if area2 < 1e-9:
        return 0.0
    total = 0.0
    for (ax, ay), (bx, by) in (((x2, y2), (x3, y3)), ((x1, y1), (x3, y3)),
                               ((x1, y1), (x2, y2))):
        edge = math.hypot(bx - ax, by - ay)
        if edge < 1e-9:
            return 0.0
        total += edge / area2            # 1 / h_i  with  h_i = area2 / edge
    return total


def plane_reading(pts, drops, grade_cap: float, noise_m: float,
                  quantum_m: float):
    """The plane's over-cap reading, or ``None`` when the triangle is
    lawful under SOME crown declaration compatible with the field.

    ``pts`` are three ``(x, y, z)``; ``drops`` the per-vertex crown drops
    as READ FROM THE FIELD — a float when declared, ``None`` when absent.
    The plane is evaluated in UNCROWNED space ``z' = z + drop`` (the
    solver's space, part 30).  An UNDECLARED vertex is unknown, not on the
    ridge: its drop lies anywhere in ``[0, max declared drop]``, so the
    triangle is judged under both ends of that interval (the plane-check
    form of ``grade_law.crown_pair_offset_interval``) and is lawful if
    either reading is — measured 2026-09-04: a taxiway STUB triangle on a
    crowned runway's edge (two edge vertices declared 0.30 m, the stub's
    own vertex undeclared) read 15–28 % under the ridge default and 1.3–1.5
    % raw.  A triangle with NO declared vertex reads raw (byte-identical
    to the unlifted check).  The allowance is ``cap · dist + noise_m +
    plane_fit_noise · dist`` (see :func:`plane_fit_noise`).  Returns
    ``(grad, dist, de, lo_pt, hi_pt, lo_z, hi_z)`` for the LEAST over-cap
    compatible reading."""
    known = [d for d in drops if d is not None]
    top = max(known) if known else 0.0
    choices = [[float(d)] if d is not None else ([0.0, float(top)] if known else [0.0])
               for d in drops]
    fit_noise = plane_fit_noise(pts) * (0.5 * quantum_m)
    best = None
    for lift in itertools.product(*choices):
        lifted = [(x, y, z + dz) for (x, y, z), dz in zip(pts, lift)]
        (x1, y1, z1), (x2, y2, z2), (x3, y3, z3) = lifted
        ux, uy, uz = x2 - x1, y2 - y1, z2 - z1
        vx, vy, vz = x3 - x1, y3 - y1, z3 - z1
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        if abs(nz) < 1e-6:
            return None                    # degenerate in the xy plane
        gx, gy = -nx / nz, -ny / nz
        grad = math.hypot(gx, gy)
        if grad < 1e-9:
            return None
        ghx, ghy = gx / grad, gy / grad
        proj = sorted((q[0] * ghx + q[1] * ghy, q[2], q) for q in lifted)
        lo_p, lo_z, lo_pt = proj[0]
        hi_p, hi_z, hi_pt = proj[-1]
        dist = hi_p - lo_p
        de = abs(hi_z - lo_z)
        allowance = grade_cap * dist + noise_m + fit_noise * dist
        if de <= allowance:
            return None                    # lawful under this declaration
        excess = de - allowance
        if best is None or excess < best[0]:
            best = (excess, (grad, dist, de, lo_pt, hi_pt, lo_z, hi_z))
    return None if best is None else best[1]


# (The old WITHIN_SHAPE_MAX_PAIR_DIST_M distance cap was removed: the
# within-shape check is now uncapped + visibility-gated — see
# _check_within_shape.)


def _lateral_cap_tag(way: "Way") -> Optional[float]:
    """The LATERAL-CONTIGUITY cap the build stamped on this way
    (``o4_grade_law_cap``, owner FINAL 2026-08-02 clause 2), or ``None``.

    The solver reads the same number off ``BuiltShape.lateral_cap`` through
    ``grade_graph._body_cap`` — one law, two readers."""
    raw = way.tags.get("o4_grade_law_cap")
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


#: §37 (1) (owner RULINGS 2026-09-13q KCLT item 5, spec
#: ``auto-patch-v2/design-surface-spec.md`` §37): the tag v2 stamps for the
#: LATERAL-CONTIGUITY cap.  It binds the road's CROSS-SECTION pairs only —
#: the road keeps its own longitudinal law — which is why it is a tag of
#: its own and not ``o4_grade_law_cap`` (that one binds a way's whole
#: within-shape reading, and v1's meaning of it is untouched).
LATERAL_CAP_T_TAG = "o4_grade_law_cap_t"


#: §34 (9) THE PINCHED RAMP (owner RULINGS 2026-09-14ak; the census read
#: RULED in 2026-09-14am, the 12m class "a build steeper than the judged
#: cap mints a violation by construction").  The tag ``pipeline/
#: publication.face_tags`` stamps on a ramp face whose climb ENDED at an
#: airside-locked service road's edge: its within-shape LONGITUDINAL cap is
#: LIFTED — the ruling verbatim, "whatever grade the span requires is
#: lawful".
#:
#: THE LIFT IS THE PRESENCE, NOT THE VALUE (the value names the grade the
#: run was DESIGNED at, for a report).  The axis average is not the
#: requirement: OTHH's ``route7`` pinch is 5.1 m of axis at 36.98 %, but
#: its ramp's two long edges run 4.93 m and 3.81 m and the emitted ring
#: carries a 1.12 m chord at 85.8 % — a cap set to the designed grade would
#: leave 9 of the 20 rows the ruling calls lawful.
LIFTED_CAP_TAG = "o4_grade_law_cap_lifted"

#: How many within-shape pairs the §34 (9) lift took, and on how many ways
#: — counted-never-hidden, reported beside the family.
_LIFTED_CAP_STATS: Dict[str, int] = {"pairs": 0, "ways": 0}

#: §50.2 Y20 (owner RULINGS 2026-09-18d (3) / 18f): how many within-shape
#: pairs read the PUBLISHED runway cap instead of this file's flat v1
#: ``ROLE_GRADE_LIMITS["runway"]``, and on how many ways — in BOTH
#: directions (the published cap is LOOSER for code 1/2 and any yielded
#: runway, STRICTER for an un-yielded code 4 at 1.25 %).  Counted, never
#: hidden: a cap the census applied reports its own size.
_RUNWAY_CAP_STATS: Dict[str, int] = {"pairs": 0, "ways": 0,
                                     "looser": 0, "stricter": 0}

#: 30ah (1) TAXIWAYS YIELD WITH THEIR RUNWAY (owner RULINGS 2026-09-30ah
#: (1), issue #135): the way tag the build stamps on a taxi-family face
#: TIED to a yielded runway — the yielded longitudinal cap it priced the
#: face at (``auto_patch_v2.pipeline.publication.TAXI_YIELD_CAP_TAG``;
#: sidecar ``taxi_yield_caps`` is the per-face record, evidence here).
#: Scoped to the way by construction: only a tied face carries it.
TAXI_YIELD_CAP_TAG = "o4_grade_law_cap_taxi_yield"

#: 30ah (1): how many within-shape pairs the taxi yield repriced, on how
#: many ways — counted, never hidden.
_TAXI_YIELD_STATS: Dict[str, int] = {"pairs": 0, "ways": 0}


def _lifted_cap_tag(way: "Way") -> Optional[float]:
    """The §34 (9) LIFT on this way (:data:`LIFTED_CAP_TAG`), as the
    designed grade it names, or ``None``.

    Scoped to the WAY, by construction: the pinched run's own face carries
    the tag and nothing else does, so the lift can never reach a
    neighbouring taxi/apron/road face (the ruling: "the lift applies to
    the pinched ramp faces only")."""
    raw = way.tags.get(LIFTED_CAP_TAG)
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _taxi_yield_tag(way: "Way") -> Optional[float]:
    """30ah (1): the YIELDED taxi cap the build stamped on this way
    (:data:`TAXI_YIELD_CAP_TAG`), or ``None``."""
    raw = way.tags.get(TAXI_YIELD_CAP_TAG)
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _taxi_yield_pair_cap(c: "ShapePairConstraint", body: Optional[float]
                         ) -> Optional[float]:
    """30ah (1) TAXIWAYS YIELD WITH THEIR RUNWAY: the cap a within-shape
    pair on a TIED taxi-family way is priced at — THE engine reader,
    ``auto_patch_v2.constraints.precedence.taxi_cap_for(cap, tag)`` (one
    law, both readers; ``tests/test_harness.py`` twins the identity).

    Only a pair at the way's BODY cap (or already at a looser stretch
    reading) yields: a pair the law TIGHTENED — a pad endpoint at the
    pad's cap, a frontage / portion pair, a cross-section — keeps its
    stricter law, exactly as the generator's ``min(face cap, pad cap)``.
    ``None`` where nothing changes (no tag, a road cross-section, a cap
    already at or above the yield)."""
    tag = _taxi_yield_tag(c.way)
    if tag is None or c.transverse_road or body is None:
        return None
    if c.cap < body - 1e-12:
        return None
    from auto_patch_v2.constraints.precedence import taxi_cap_for
    got = taxi_cap_for(c.cap, tag)
    return got if got > c.cap + 1e-12 else None


def _lateral_cap_t_tag(way: "Way") -> Optional[float]:
    """The TRANSVERSE lateral-contiguity cap the build stamped on this way
    (:data:`LATERAL_CAP_T_TAG`, §37 (1)), or ``None``."""
    raw = way.tags.get(LATERAL_CAP_T_TAG)
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _ring_width_m(pts: List[Tuple[float, float]]) -> float:
    """The ring's WIDTH: the short side of its minimum rotated rectangle
    (the same reading as ``auto_patch_v2.constraints.apron.face_width``)."""
    if len(pts) < 3:
        return 0.0
    try:
        from shapely.geometry import Polygon as _Poly
        from auto_patch_v2.geom.rotated_rect import rotated_rectangle
        poly = _Poly(pts)
        if poly.area < 1e-6:
            return 0.0
        rect = rotated_rectangle(poly)          # the engine's ONE guard
        coords = list(rect.exterior.coords)
    except Exception:
        return 0.0
    sides = [math.hypot(coords[k + 1][0] - coords[k][0], coords[k + 1][1] - coords[k][1])
             for k in range(len(coords) - 1)]
    sides = [sd for sd in sides if sd > 0.0]
    return float(min(sides)) if sides else 0.0


def mark_apron_edge_portions(ways: List["Way"],
                             nodes: Dict[str, Tuple[float, float]],
                             ll_to_m) -> int:
    """CAP BY EDGE PORTION (owner RULINGS 2026-09-04t-2, refining
    2026-07-06): a junction / road stamped ``o4_grade_law='apron'`` takes
    the apron cap only on the portion ALONG the apron — the contiguous
    runs of its ring whose edges are SHARED with an apron ring (same node
    ids) and whose length is at least ``APRON_EDGE_PORTION_MIN_WIDTH_RATIO``
    × the way's width; a shorter shared run is a MOUTH (a corridor joining
    or leaving the apron) and the way keeps its own cap there and
    everywhere off the run.  Marks every such way (``apron_portion_runs``,
    possibly empty) and returns how many were marked.  Run ONCE per parse,
    before any check, so every cap reader sees one reading."""
    apron_nids: set = set()
    for w in ways:
        if law_role(w) == "apron":
            apron_nids.update(w.nids)
    n_marked = 0
    for w in ways:
        if w.tags.get("o4_grade_law") != "apron" or law_role(w) == "apron":
            continue
        ring = w.nids[:-1] if (len(w.nids) > 1 and w.nids[0] == w.nids[-1]) else list(w.nids)
        ring = [n for n in ring if n in nodes]
        n = len(ring)
        w.apron_portion_runs = ()
        n_marked += 1
        if n < 2:
            continue
        xy = [ll_to_m(*nodes[nid]) for nid in ring]
        width = _ring_width_m(xy)
        shared = [ring[i] in apron_nids and ring[(i + 1) % n] in apron_nids
                  for i in range(n)]

        def _len(i: int) -> float:
            (ax, ay), (bx, by) = xy[i], xy[(i + 1) % n]
            return math.hypot(bx - ax, by - ay)

        runs: List[List[str]] = []
        if all(shared):
            runs = [list(ring)] if sum(_len(i) for i in range(n)) >= \
                _APRON_EDGE_PORTION_RATIO * width else []
        else:
            start = next(i for i in range(n) if not shared[i])
            cur: List[str] = []
            cur_len = 0.0
            for k in range(1, n + 1):
                i = (start + k) % n
                if shared[i]:
                    if not cur:
                        cur = [ring[i]]
                    cur.append(ring[(i + 1) % n])
                    cur_len += _len(i)
                elif cur:
                    if cur_len >= _APRON_EDGE_PORTION_RATIO * width:
                        runs.append(cur)
                    cur, cur_len = [], 0.0
            if cur and cur_len >= _APRON_EDGE_PORTION_RATIO * width:
                runs.append(cur)
        w.apron_portion_runs = tuple(frozenset(r) for r in runs)
    return n_marked


def _apron_portion_pair(way: "Way", nid_a: str, nid_b: str) -> bool:
    """Both endpoints inside ONE long shared-apron run of ``way``."""
    runs = way.apron_portion_runs
    return bool(runs) and any(nid_a in r and nid_b in r for r in runs)


def _role_grade_limit(way: "Way",
                      default_grade: float) -> Optional[float]:
    """Resolve the within-shape grade limit for a way.

    Looks up the way's ``role`` tag in ``ROLE_GRADE_LIMITS`` (the
    single source of truth in ``auto_patch.config``):

    * Returns the role-specific limit (decimal, e.g. 0.015) if
      the role is present.
    * Returns ``None`` if the role is explicitly mapped to ``None``
      (skip the check — vertical structures, terrain-following
      outlines).
    * Falls back to ``default_grade`` when the role is absent
      from the dict (unknown role; use the function-argument
      cap so behaviour stays compatible with un-tagged input).
    """
    role = law_role(way)
    # A ROLE-LESS ARTICULATION WAY HAS NO GRADE LAW OF ITS OWN (#1512;
    # ``ROLE_LESS_FEATURE_CLASSES``): a ``terrain_edge`` records where an
    # adjacent-ground ring ENDED, its chords are ring edges of the faces
    # it bounds, and those faces price them.  Falling through to the
    # caller's default cap judged KATL ``terrain_edge:22`` — a taxiway's
    # graded ring down to the service road below — as ONE 1.5 % shape:
    # 408 within-shape rows, worst 12.96 m over 180 m.
    if role is None and is_role_less_articulation(way):
        return None
    # APRON-EDGE GRADE ADOPTION (USER RULING 2026-07-06): a service
    # road/junction portion inside or alongside an apron follows the
    # apron grading rules — the build stamps ``o4_grade_law='apron'``
    # on exactly those pieces; validate them at that role's cap so both
    # readers apply the same law.
    _law_override = way.tags.get("o4_grade_law")
    # CAP BY EDGE PORTION (owner RULINGS 2026-09-04t-2): a way whose shared
    # apron runs are marked reads its OWN role cap here; the apron cap is
    # applied per PAIR on the long runs (``_apron_portion_pair``), never to
    # the whole body.  An unmarked way (a bare cap read before the marker
    # ran) keeps the 07-06 whole-body reading.
    if _law_override == "apron" and way.apron_portion_runs is not None:
        _law_override = None
    # THE FAN-RAMP LAW (owner RULINGS 21f0980): a declared fan-ramp zone
    # piece is apron ground between two adjacent building frontages,
    # clear of every aircraft-movement surface, and holds the ZONE cap.
    # Resolved by the ONE function the solver's cap resolvers read
    # (``config.fan_ramp_law_cap``); it RELAXES, so it is answered before
    # the strict role table below.  Returned WITHOUT the lateral minimum:
    # the lateral-contiguity law binds ROADS (its own role set), never an
    # apron piece, so there is no cap for it to compose with here.
    _fan_cap = _fan_ramp_law_cap(_law_override)
    if _fan_cap is not None:
        return _fan_cap
    # TAXIWAY-EDGE ADOPTION (USER RULING 2026-07-07): a service-road
    # portion inside/alongside a taxiway follows the taxiway grade law
    # (1.5 %, letter-aware).  The build stamps ``o4_grade_law='taxi'`` +
    # ``code_letter``; validate at the same letter-aware cap the solver
    # used so both readers apply the same law.
    if _law_override == "taxi":
        base = taxi_grade_cap_for_letter(way.tags.get("code_letter"))
    elif _law_override and _law_override in ROLE_GRADE_LIMITS:
        base = ROLE_GRADE_LIMITS[_law_override]
    # Size-dependent taxiway cap (gate TAXI_GRADE_BY_WIDTH): a sized
    # taxiway carries the ICAO code letter the build stamped on it; code
    # A/B (narrow, <15 m) validate at 3 %, C–F at 1.5 % — ICAO Annex 14
    # §3.9.8.  Mirrors the solver's per-shape cap so the validator and
    # build stay in lockstep.  Patches without the tag (gate off / older
    # builds) fall through to the uniform role cap below.
    # A JUNCTION THAT CARRIES A LETTER is priced at it (RULINGS
    # 2026-09-04q-2: a route-proximity junction inherits the code letter of
    # the taxi chain(s) it serves).  v1 never stamps ``code_letter`` on a
    # junction (``config.TAXI_GRADE_WIDTH_ROLES`` excludes it, and its
    # solver keeps the tighter rate), so a v1 patch reads exactly as before;
    # the v2 emitter stamps the inherited letter, and the oracle prices the
    # cap the solver bound — one law, both readers.
    elif (role in TAXI_GRADE_WIDTH_ROLES or role == "junction") \
            and way.tags.get("code_letter"):
        base = taxi_grade_cap_for_letter(way.tags.get("code_letter"))
    elif role in ROLE_GRADE_LIMITS:
        base = ROLE_GRADE_LIMITS[role]
    else:
        base = default_grade
    # LATERAL-CONTIGUITY LAW (owner FINAL 2026-08-02, clause 2): the piece
    # carries the strictest cap of its laterally-contiguous cross-section.
    # A MINIMUM, never a relaxation — the same composition
    # ``grade_graph._body_cap`` applies on the solver side.
    lat = _lateral_cap_tag(way)
    if lat is not None and base is not None:
        return min(base, lat)
    return base


def _pair_grade_limit(way_a: "Way", way_b: "Way",
                      default_grade: float) -> Optional[float]:
    """Resolve the cross-shape grade limit between two ways.

    Returns ``None`` (= skip the pair) when either way's role is
    on the skip-list (boundary, retaining_wall,
    groundside_pavement) — these are intentionally at terrain
    elevations or stacked at different vertical layers (a
    retaining_wall sitting at apt_elev above a tunnel_ramp at
    apt_elev−8m at the same XY is not an elevation
    "disagreement"; the wall and the ramp are different terrain
    layers by design).

    Otherwise returns the more restrictive of the two role's
    grade caps so close-but-not-shared vertices satisfy both
    surfaces' grade rules.
    """
    a = _role_grade_limit(way_a, default_grade)
    if a is None:
        return None
    b = _role_grade_limit(way_b, default_grade)
    if b is None:
        return None
    return min(a, b)


# Groundside pavement (vehicle roads, curbside drop-off, parking) is
# deliberately SEPARATED from airside pavement by a clearance gap and a
# retaining / vertical wall (user 2026-05-28): the two surfaces are NOT meant to
# be flush and can legitimately differ by several metres.  So the cross-shape
# STEP checks below — which assume neighbouring pavement should be vertically
# continuous — must NOT fire across the airside <-> groundside boundary.  (Each
# side's own within-shape grade still applies.)
# ``tunnel_ramp`` (the depressed-road plates + portal ramps) is the same class
# (user 2026-06-10): the road runs at apt_elev−8 m, clipped 0.5 m short of all
# airside pavement — the 8 m face across that designed gap is the retaining
# wall, not an elevation defect.  KPHX's ZDP aprons abutting Sky Harbor Blvd
# fired 307 step / 32 cross warnings on this designed separation.
# ONE PARTITION, BOTH SIDES (cycle 8, the projection-partition round).
# The solve's RECEIVER set and this census's SIDE split are the same law:
# ``layout.GROUNDSIDE_ROLES`` is the registry's copy and this reads it, so
# a role added to one side cannot silently miss the other (the lockstep
# pattern the frontage-gap lesson bought).  The literal below is the
# no-engine fallback for the bare-patch CLI, and the harness twin
# ``tests/test_harness.py`` asserts the two agree.
try:                                                   # pragma: no cover
    from harness.law_support.roles import GROUNDSIDE_ROLES as _LAYOUT_GS_ROLES
    _GROUNDSIDE_ROLES = set(_LAYOUT_GS_ROLES)
except Exception:                                      # pragma: no cover
    _GROUNDSIDE_ROLES = {"groundside_pavement", "service_road",
                         "service_junction", "tunnel_ramp"}


def _is_groundside(way: "Way") -> bool:
    return law_role(way) in _GROUNDSIDE_ROLES


# THE ROAD FAMILY, from THE LAW (``grade_law.ROAD_ROLES``).  RULINGS
# 2026-08-25g puts the road CROSS-SECTION limit on this exact set, so a
# second spelling here would be two laws over two populations — the
# census-wrapper defect.  The literal is the no-engine fallback only, and
# ``tests/test_road_cross_section.py`` asserts the two agree.
try:                                                   # pragma: no cover
    from harness.law_support.grade_law import ROAD_ROLES as _LAW_ROAD_ROLES
    _ROAD_FAMILY_ROLES = set(_LAW_ROAD_ROLES)
except Exception:                                      # pragma: no cover
    _ROAD_FAMILY_ROLES = {"service_road", "service_junction"}

# ══════════════════════════════════════════════════════════════════════
# ROLE-LESS FEATURE WAYS SIDE WITH THEIR HOST
# (lead ruling 2026-08-07, nidfix2 escalation (a))
# ══════════════════════════════════════════════════════════════════════
#
# THE DEFECT.  A handful of emitted ways carry an ``o4_feature`` tag and NO
# ``role`` tag at all — HECA's 232-way population: ``shape_interior_ring``
# 92, ``gap_interior_ring`` 88, ``gap_drainage_spine`` 49, ``crown_spine``
# 3.  They are ARTICULATION geometry (a shape's hole boundary, a breakline
# inside a gap face, a crown ridge), not surfaces.  Judged as surfaces they
# fall through ``_role_grade_limit``'s unknown-role branch to the CALLER's
# default cap — 1.5 % in the law-true frame — and through ``_is_groundside``
# to AIRSIDE, whatever their host actually is.  Measured on the frame of
# record: three ``shape_interior_ring`` rows, every one of them hosted by a
# ``service_junction`` (an 8 % GROUNDSIDE surface), reported as airside 1.5 %
# violations; two of the three duplicate their host way's whole vertex set,
# so that geometry was being judged twice.
#
# THE RULING.  "They take the ROLE AND SIDE of their HOST shape and are
# judged at the host's cap; where their geometry duplicates a host way's,
# rows belong to the HOST ONLY — one geometry, one row set; never
# airside-default at 1.5 %, never a double-count."
#
# WHAT IS IMPLEMENTED — AND THE CAP CLAUSE, NOW LAW (L-1).
# Role, side and the duplicate disposition landed first, under the
# ADJUDICATION-ONLY materiality-floor spec ("law, generation and law-true
# counts unchanged"), so "JUDGED AT THE HOST'S CAP" was deliberately left
# out then.  It is IN now: spec ``tunnel-ramp-cut-boundaries-spec.md`` §3
# (L-1) makes it law, because ruling 4's ramp/pavement cut turns every
# tunnel-ramp cut edge into a role-less ``shape_interior_ring`` — the hole
# the cut leaves in the pavement — and OTHH's two rings (-12315/-12316)
# minted 78 step + 9 within-shape rows purely by falling through to the
# CALLER's default cap (1.5 %) and to AIRSIDE, while the ring's own host is
# the groundside tunnel ramp whose vertices it literally is (4 % then,
# 8 % since RULINGS 2026-09-12m: this clause is the HOST CAP, not a number).
#
# THE SCOPE, AND WHY IT IS NOT A ROLE STAMP.  The cap clause is applied
# through ``law_role`` — ONE accessor, read by the ONE cap resolver
# (``_role_grade_limit``), the ONE side partition (``_is_groundside``) and
# the road-family test in ``_airside_groundside_pair``.  The ``role`` tag
# itself is still NOT written, and that is the difference between JUDGING a
# ring at its host's cap and ADMITTING it into its host's laws: a stamped
# ``role`` also selects a way into ``_DRAINAGE_MIN_ROLES`` /
# ``_STRIP_PAVEMENT_ROLES``, which on the frame of record MINTED a phantom
# drainage-minimum row by treating an articulation ring as a surface that
# must drain.  ``law_role`` moves the CAP and the SIDE — what the spec
# names — and moves no way into a law it is not a surface of.
# ``HOST_CAP_FEATURE_CLASSES`` is the scope: the INTERIOR RING classes the
# spec names.  ``gap_drainage_spine`` keeps reporting-only host resolution
# (it is a breakline, not a ring, and it is the class that minted the
# phantom row); ``crown_spine`` is inert either way.
#
# TWO HOST RESOLVERS, ONE NOTION, each named on the row it stamps:
#
#   ``shared_nodes``       — a ``shape_interior_ring``'s nids ARE its host's
#                            already-interned vertices (``layout.to_osm``:
#                            "the nids are the already-interned
#                            exterior/wall vertices, so nothing new is
#                            created here").  The host is the role-carrying
#                            way sharing the MOST of them.
#   ``drainage_parents``   — a ``gap_drainage_spine``'s nodes are NEW ids
#                            shared with nothing, so node sharing cannot
#                            answer.  Its host is the bounding pavement the
#                            DRAINAGE LAW ITSELF already selected
#                            (``grade_law.drainage_spine_parents``, the same
#                            function ``gap_fill`` ranks with) — never a
#                            second predicate invented here.
#
# ``gap_interior_ring`` and ``crown_spine`` are open breaklines skipped by
# ``_parse_osm`` and consumed by no law, so they mint no rows and there is
# nothing to side; they are named in the register anyway, because a class
# absent from a register is a class the next reader re-discovers by hand.
ROLE_LESS_HOST_RULING = (
    "2026-08-07 (lead, nidfix2 escalation (a)) — Role-less feature ways "
    "side with their host")

#: The ``o4_feature`` classes the emitter writes with NO ``role`` tag.
#: NOTE (blast role-literal hazard): these are ``layout.to_osm`` literals.
ROLE_LESS_FEATURE_CLASSES: Tuple[str, ...] = (
    "shape_interior_ring",
    "gap_interior_ring",
    "gap_drainage_spine",
    "crown_spine",
    # THE TERRAIN EDGE (owner RULINGS 2026-09-10b/10c; spec §19.3 C12):
    # an open way recording where an adjacent-ground ring was ENDED at a
    # rim road or a crest.  Role-less like the crown spine and for the
    # same reason: its chords ARE ring edges of the faces it bounds, it
    # carries no grade law of its own, and the ring is judged as itself.
    "terrain_edge",
    # THE APRON INTERIOR LATTICE (spec heca-apron-round2 Amendment 1
    # §1b): open constrained breakline ways carrying interior apron
    # anchors as per-node ``alt_abs``.  Role-less like the spines, and
    # for the same reason — a phantom closing pseudo-edge across the
    # apron would mint artifact pairs the solver never constrained.
    # Its real law is the ``apron_lattice_membrane`` family, which
    # prices each published edge against the solve's own budget.
    "apron_lattice",
    # APRON SPINE STATIONS (spec heca-apron-round3 §1): the interior
    # CENTERLINE stations of an aircraft taxi axis crossing an apron,
    # one open way per crossing.  Role-less and open for the lattice's
    # reason — a phantom closing pseudo-edge back across the apron would
    # mint artifact pairs the solver never constrained.  Its law is the
    # SAME registered family as the lattice's,
    # ``apron_lattice_membrane``: the station edges extend the same
    # sidecar publication, because the lattice and the stations are ONE
    # membrane (RULINGS 2026-08-26b item 4, "join seamlessly").
    "apron_spine_station",
    # THE STRUCTURE RIM (auto_patch_v2 ``emit.osm_adapter.RIM_FEATURE``;
    # RULINGS 2026-09-06b (1)): the at-grade ring round a below-grade
    # structure's void (a tunnel trench, a basin) — a closed constrained
    # way the mesh makes the wall up to, in place of the retired
    # ``retaining_wall`` band.  Role-less like the hole rings and for the
    # same reason: it is articulation geometry (the ground's own edge),
    # not a surface; its vertices are the cut pavement's own where it
    # shares them and the DEM where bare.  Judged by no ring law.
    "structure_rim",
    # THE BANK FOOT (auto_patch_v2 ``emit.osm_adapter.BANK_FEATURE``; owner
    # RULINGS 2026-09-09e, spec ``auto-patch-v2/design-surface-spec.md``
    # §9): the ring ON THE DEM outside every patch-boundary ring, which
    # the mesh triangulates the 1:3 bank up to.  Role-less like the rim and
    # for a stronger reason — it IS the terrain, it carries NO grade law of
    # its own, and it has no host to inherit a cap from (so it is
    # deliberately NOT in ``HOST_CAP_FEATURE_CLASSES``).  Judged as a
    # surface it would mint one row per 33 % bank chord at the caller's
    # 1.5 % default.
    "bank_foot",
)

#: The subset of :data:`ROLE_LESS_FEATURE_CLASSES` whose members are judged
#: at their HOST's role and cap — spec ``tunnel-ramp-cut-boundaries-spec.md``
#: §3 (L-1), "a role-less ``shape_interior_ring`` way is judged at its HOST
#: shape's role/cap ... not at airside defaults".  Interior RINGS only: they
#: are a host shape's own hole boundary, carrying the host's own interned
#: vertices, so the host's law is the only law that ever described them.
#: A class outside this set keeps host resolution for REPORTING only.
HOST_CAP_FEATURE_CLASSES: Tuple[str, ...] = (
    "shape_interior_ring",
    "gap_interior_ring",
)

#: The in-memory tags the host resolvers stamp.  They are NEVER written to a
#: patch — an emitted way carries none of them — so a stamped tree and a
#: freshly parsed one differ only in what the REPORT can say.
HOST_WAY_TAG = "o4_host_way"
HOST_ROLE_TAG = "o4_host_role"
HOST_SOURCE_TAG = "o4_host_source"
HOST_SHARED_NODES_TAG = "o4_host_shared_nodes"
HOST_DUPLICATE_TAG = "o4_host_duplicate"

try:                                                   # pragma: no cover
    from harness.law_support.roles import AUTHORITY_RANK as _LAYOUT_AUTHORITY_RANK
except Exception:                                      # pragma: no cover
    _LAYOUT_AUTHORITY_RANK = {}


def _authority_rank(role: Optional[str]) -> int:
    """The emitter's OWN airside-first precedence rank for a role
    (``layout.AUTHORITY_RANK``); unnamed roles rank last.  Used only to
    break a host TIE deterministically, so the winner of "two shapes share
    the same number of this ring's vertices" is the one the emitter itself
    would let author the value."""
    return _LAYOUT_AUTHORITY_RANK.get(role, len(_LAYOUT_AUTHORITY_RANK) + 1)


def resolve_feature_hosts(ways: List["Way"],
                          feature_ways: "Optional[List[Way]]" = None) -> dict:
    """Stamp every ROLE-LESS feature way in ``ways`` with its HOST shape.

    Returns ``{feature wid: {...}}`` — the host way id, its role, how many
    of the feature way's DISTINCT nodes the host carries, how many it has,
    and whether the host's vertex set COVERS the feature way's (the
    ruling's "duplicates a host way's geometry").

    THE ``role`` TAG ITSELF IS STILL NOT WRITTEN.  A role tag is LAW
    INPUT twice over: it resolves a cap and a side, AND it selects a way
    into ``_DRAINAGE_MIN_ROLES`` / ``_STRIP_PAVEMENT_ROLES``.  Stamping it
    MEASURABLY moves the population — on the frame of record it removed two
    within-shape rows and MINTED one phantom drainage-minimum row by
    admitting an articulation ring into that law's surface set.  So L-1
    (spec ``tunnel-ramp-cut-boundaries-spec.md`` §3) takes the first half
    only: an INTERIOR RING (:data:`HOST_CAP_FEATURE_CLASSES`) is JUDGED at
    its host's cap and side through :func:`law_role`, and joins no law it
    is not a surface of.  The adjudication clause is unchanged: a row whose
    geometry the host already carries is marked ``role_less_host_duplicate``
    (one geometry, one row set), and every row's reported role and side are
    read through ``effective_role``.  A way whose host cannot be resolved is
    left exactly as parsed.

    Called once, from ``run_checks``, before any check runs.
    """
    hosts: dict = {}
    candidates = [w for w in ways if w.tags.get("role")]
    if not candidates:
        return hosts
    owner: Dict[str, List["Way"]] = {}
    for w in candidates:
        for nid in set(w.nids):
            owner.setdefault(nid, []).append(w)
    pool = list(ways) + list(feature_ways or ())
    for w in pool:
        if w.tags.get("role"):
            continue
        if w.tags.get("o4_feature") not in ROLE_LESS_FEATURE_CLASSES:
            continue
        distinct = set(w.nids)
        share: Dict[str, int] = {}
        by_wid: Dict[str, "Way"] = {}
        for nid in distinct:
            for h in owner.get(nid, ()):
                share[h.wid] = share.get(h.wid, 0) + 1
                by_wid[h.wid] = h
        if not share:
            continue
        # Most shared vertices wins; ties go to the emitter's own
        # airside-first authority order, then to the lowest way id — a
        # host that depends on dict iteration order is not a measurement.
        best_wid = sorted(
            share, key=lambda k: (-share[k],
                                  _authority_rank(by_wid[k].tags.get("role")),
                                  str(k)))[0]
        host = by_wid[best_wid]
        n_shared = share[best_wid]
        duplicate = (n_shared == len(distinct) and len(distinct) >= 3)
        w.tags[HOST_WAY_TAG] = str(host.wid)
        w.tags[HOST_ROLE_TAG] = host.tags["role"]
        w.tags[HOST_SOURCE_TAG] = "shared_nodes"
        w.tags[HOST_SHARED_NODES_TAG] = str(n_shared)
        if duplicate:
            w.tags[HOST_DUPLICATE_TAG] = "1"
        hosts[str(w.wid)] = {
            "feature": w.tags.get("o4_feature"),
            "host_way": str(host.wid),
            "host_role": host.tags["role"],
            "host_source": "shared_nodes",
            "shared_nodes": n_shared,
            "n_nodes": len(distinct),
            "duplicate": duplicate,
        }
    return hosts


def law_role(way: "Way") -> Optional[str]:
    """THE ROLE THE LAW JUDGES THIS WAY AT — its own ``role`` tag, or, for
    a role-less INTERIOR RING (:data:`HOST_CAP_FEATURE_CLASSES`), its
    resolved HOST's (spec ``tunnel-ramp-cut-boundaries-spec.md`` §3, L-1).

    THE single accessor for that question.  Its three readers are the ONE
    cap resolver (:func:`_role_grade_limit`), the ONE side partition
    (:func:`_is_groundside`) and the road-family test in
    :func:`_airside_groundside_pair` — so a ring is judged at its host's
    cap and on its host's side, in the CLI, the census and the pytest
    fixtures alike (one code path; ``tests/test_harness.py`` twin-asserts
    that no reader of the raw tag reappears beside them).

    It deliberately does NOT stamp ``role``: membership of the surface
    laws (``_DRAINAGE_MIN_ROLES``, ``_STRIP_PAVEMENT_ROLES``, …) still
    reads the raw tag, so an articulation ring is judged at its host's cap
    without being admitted to laws it is not a surface of.  A way whose
    host did not resolve reads exactly as parsed."""
    if way is None:
        return None
    tags = getattr(way, "tags", None) or {}
    own = tags.get("role")
    if own:
        return own
    if tags.get("o4_feature") in HOST_CAP_FEATURE_CLASSES:
        return tags.get(HOST_ROLE_TAG) or None
    return None


def is_role_less_articulation(way: "Way") -> bool:
    """A role-less feature way the law judges at NO cap: a
    :data:`ROLE_LESS_FEATURE_CLASSES` member that is not an interior ring
    judged at its host's (:data:`HOST_CAP_FEATURE_CLASSES`)."""
    tags = getattr(way, "tags", None) or {}
    feature = tags.get("o4_feature")
    return (not tags.get("role") and feature in ROLE_LESS_FEATURE_CLASSES
            and feature not in HOST_CAP_FEATURE_CLASSES)


def effective_role(way: "Way") -> Optional[str]:
    """The way's own ``role``, or — for ANY ROLE-LESS feature way — its
    resolved HOST's (lead ruling 2026-08-07).

    The REPORTING accessor, wider than :func:`law_role`: it sides every
    role-less class, including the breaklines the law still judges as
    parsed, so ``row_roles`` / ``row_side`` / ``row_runway_family`` — the
    accessors a REPORT is built from — never present an articulation way
    as an airside-by-default surface."""
    if way is None:
        return None
    tags = getattr(way, "tags", None) or {}
    return tags.get("role") or tags.get(HOST_ROLE_TAG) or None


def role_less_host_duplicate(row) -> bool:
    """True when EVERY way of ``row`` is a role-less feature way whose host
    COVERS its vertex set — the ruling's "rows belong to the HOST ONLY".

    Both ways, deliberately, exactly as ``_mark_disconnected`` requires both
    endpoints: a row between an articulation ring and a DIFFERENT shape is a
    statement about that pair, and the host does not own it."""
    a = getattr(row, "way_a", None) or getattr(row, "way_v", None)
    b = getattr(row, "way_b", None) or getattr(row, "way_e", None)
    ws = [w for w in (a, b) if w is not None]
    if not ws:
        return False
    return all((getattr(w, "tags", None) or {}).get(HOST_DUPLICATE_TAG)
               for w in ws)


def _airside_groundside_pair(way_a: "Way", way_b: "Way") -> bool:
    """True iff a designed wall separates the two ways: exactly one is
    groundside, OR exactly one is ROAD-family (s79 Step D) — a
    ground-vehicle road grades at 5 % from its apron mouth down to
    terrain, so where it runs beside curbside groundside (the CYXY
    pav[1] ramp: a 6.5 m retaining wall vs the parking lot) or beside
    airside pavement, the vertical seam is by design.  Road↔road pairs
    stay checked — the road network itself is one continuous surface.
    (Both-groundside-family pairs previously slipped the exactly-one
    test and fired 151 false steps at the CYXY ramp.)"""
    a_road = law_role(way_a) in _ROAD_FAMILY_ROLES
    b_road = law_role(way_b) in _ROAD_FAMILY_ROLES
    if a_road != b_road:
        return True
    return _is_groundside(way_a) != _is_groundside(way_b)


# The step checks enforce vertical continuity only where two shapes actually
# TOUCH (share a boundary).  Beyond this perpendicular contact distance the
# shapes are separated by a GAP (no pavement between them) and a height
# difference is allowed (user 2026-05-28) — do not flag it.  Genuinely adjacent
# pavement shares welded / conformance-inserted vertices (contact ~0); the
# documented real case (a junction edge ~0.3 m alongside a sloped rect) stays
# within this tolerance, while gapped neighbours 2-5 m apart are excluded.
_STEP_CONTACT_TOL_M = 1.0


# _GRADE_VISIBILITY_BUFFER_M now imported from auto_patch.config (single source
# of truth) — see the import block above.


@dataclass
class ShapePairConstraint:
    """One within-shape grade constraint on a vertex pair (the SINGLE source
    of truth for the constrained pair set — consumed by the validator; the
    feasibility oracle that was its other consumer,
    ``tools/attic/grade_feasibility_audit.py``, was retired by the cycle-7.5
    instrument sweep).  The grade law
    is ``|elev_a - elev_b| <= cap * dist`` plus the emit/weld quantization
    envelope, folded into ``allowance`` by :func:`_pair_grade_allowance`
    (``max(route-baked budget, cap*dist)`` — never TIGHTER than the flat cap —
    plus the per-shape quantization noise, :func:`_pair_quant_noise_m`)."""
    way: "Way"
    nid_a: str
    nid_b: str
    xa: float
    ya: float
    ea: float
    xb: float
    yb: float
    eb: float
    dist: float
    cap: float          # decimal grade limit for this pair (role / road / ramp)
    allowance: float    # max(baked, cap*dist) + quant-noise (validator tolerance)
    # SPINE CROWN (part 30): the designed crown target of ``ea − eb``
    # (``grade_law.crown_pair_offset`` over the sidecar drop field); the
    # law is ``|(ea − eb) − offset| ≤ allowance``.  0 for uncrowned pairs.
    offset: float = 0.0
    # THE ROAD CROSS-SECTION (owner ruling RULINGS 2026-08-25g): this pair
    # is a road ring's cross-section (``grade_law.pair_is_transverse``
    # against the ring's own long axis), so its ``cap`` is the road's
    # TRANSVERSE limit and the census reports it in the
    # ``road_cross_section`` family rather than ``within_shape``.  Carried
    # ON the constraint rather than re-derived from ``cap``: a 2 % cap is
    # reachable by other routes through the chain (a narrow-taxi rate, a
    # tightened frontage), so a guess would mint or lose rows either way.
    transverse_road: bool = False


# ONE AUTHORITY (air7): the junction-family weld hubs are
# ``grade_law.JUNCTION_ROLES`` — the same set the engine's airside-scoped
# certificate (``solve.projection_law_certificate``) reads for its
# quantization allowance, so the two readers cannot drift.  The literal
# is the no-engine fallback only (the CLI-on-a-bare-patch case), and the
# certificate instrument twin asserts the two agree.
try:                                                   # pragma: no cover
    from harness.law_support.grade_law import JUNCTION_ROLES as _LAW_JUNCTION_ROLES
    _WELD_HUB_ROLES = frozenset(_LAW_JUNCTION_ROLES)
except Exception:                                      # pragma: no cover
    _WELD_HUB_ROLES = frozenset({"junction", "service_junction"})


def _pair_quant_noise_m(way: "Way") -> float:
    """Quantization allowance for a within-shape PAIR on ``way`` — the emit /
    weld micro-step envelope the pair's Δz can carry without meaning a real
    grade defect.

    Per-node ``alt_abs`` emits at 0.01 m, so an all-per-node body pair carries
    only ``ELEV_ROUNDING_NOISE_M`` of rounding.  The coarse envelope
    ``SLOPED_QUAD_ROUNDING_NOISE_M`` (0.1 m) applies to two shape classes whose
    ring edges carry a full decimetre of emit/weld displacement:

    * **Sloped-quad ways** (``altitude_high``/``altitude_low``) emit at 0.1 m
      (``bridges.py`` ``_emit_tunnel_portals`` grade_safety_margin) — a pair
      spanning the high and low corners carries a full 0.1-m round.
    * **Junction-family ways** (the emit WELD HUBS): junction rings are
      rebuilt by the conformance / planarization pass — T-vertex inserts,
      unshared-neighbour-corner inserts, epsilon-wedge welds (see the
      ``[conformance]`` / ``[pav-builder]`` junction logs) — which displace a
      short ring edge by up to the same decimetre.  A junction's short ring
      edge can therefore read a few % over its 1.5 % cap purely from that
      weld displacement (SPLP junction #68: 6 cm over 0.85 m).  On a LONG
      junction pair the absolute 0.1 m adds only a fraction of a % of grade
      headroom, so this loosens only the short weld-artifact edges, not the
      real long-range junction grade the field solver owns."""
    if "altitude_high" in way.tags and "altitude_low" in way.tags:
        return SLOPED_QUAD_ROUNDING_NOISE_M
    if way.tags.get("role") in _WELD_HUB_ROLES:
        return SLOPED_QUAD_ROUNDING_NOISE_M
    return ELEV_ROUNDING_NOISE_M


def _pair_grade_allowance(cap_allow, dist: float, way: "Way") -> float:
    """The within-shape PAIR grade tolerance ``cap × run + allowance`` (the
    symmetric quantization envelope the plane-gradient law already grants —
    ``_check_plane_gradient`` uses ``grade_cap·dist + ELEV_ROUNDING_NOISE_M``).

    ``cap × run`` is the FLAT budget ``cap_allow.flat_cap() · dist``; a
    route-decomposed BAKED allowance (``cap_allow.at`` returning an anisotropic
    ``√((cL·Δs∥)² + (cT·Δs⊥)²)`` budget) is honoured only when it EXCEEDS the
    flat budget (the curve arc-credit case) — never when it is TIGHTER, so an
    at-cap emitted pair never false-flags merely because its route projection
    trimmed the budget below the flat cap (SPJC service_road #461: 5.006 % =
    0.5 mm over the 5 % cap, but the baked budget sat 5 cm below it).  The
    quantization allowance on top is the emit/weld envelope for the shape's
    encoding (``_pair_quant_noise_m``).  The budget core is
    ``grade_law.pair_grade_budget_m`` — THE single formula shared with
    ``grade_graph_validate`` so the two pair-law readers cannot drift."""
    from harness.law_support.grade_law import pair_grade_budget_m
    return pair_grade_budget_m(cap_allow, dist) + _pair_quant_noise_m(way)


_SLOPING_RECT_OSM_ROLES = frozenset({
    "primary_parallel", "secondary_parallel", "stub", "cross_connector",
})


def _grade_context_from_osm(ways, nodes, ll_to_m, taxi_axes, seam_nids,
                            max_grade, road_zone=None, routes_m=None,
                            mesh_edges_m=None, interior_zones_m=None):
    """Build the SAME ``grade_graph.GradeContext`` the solver uses, but from the
    emitted OSM — so the grade TEST reads the one shared within-shape LAW
    (``grade_law.classify_pair`` via ``grade_graph.shape_constraints``).  Keys are
    OSM node ids (the ``GradeShape.keys`` the soft-shape reader puts on its ring),
    so the seam / building-step exemptions match by identity.  Mirrors
    ``grade_graph.build_context`` (centerlines from the apt.dat taxi axes, spine-
    less junction cap inherited from the nearest taxi rect, building-pad keys)."""
    from harness.law_support import grade_graph as GG
    from auto_patch.config import TAXI_MAX_GRADE

    centerlines = []
    axis_ridx = []
    for entry in (taxi_axes or []):
        poly, cL = entry[0], entry[1]
        if len(poly) < 2:
            continue
        # ``cL`` is a scalar (legacy split axes: one cap for the whole piece)
        # or a per-SEGMENT cap list (exact build_context mirror).
        if isinstance(cL, (list, tuple)):
            seg_caps = list(cL)[:len(poly) - 1]
            if len(seg_caps) < len(poly) - 1:
                pad = seg_caps[-1] if seg_caps else TAXI_MAX_GRADE
                seg_caps += [pad] * (len(poly) - 1 - len(seg_caps))
        else:
            seg_caps = [cL] * (len(poly) - 1)
        # 5th element = the sidecar's IS_SERVICE flag: a truck route is not
        # an aircraft spine, and ``grade_graph._spine_membership`` applies
        # that rule for both readers off this one field (cycle 9).  Absent
        # (legacy sidecar) ⇒ False, i.e. the pre-flag reading.
        centerlines.append(GG.Centerline(
            pts=poly, seg_caps=seg_caps,
            is_service=bool(entry[4]) if len(entry) > 4 else False))
        # 4th element = the BUILDER's route ordinal (identity binding);
        # legacy 3-tuple sidecars fall back to nearest-route below.
        axis_ridx.append(entry[3] if len(entry) > 3 else None)

    # ANISOTROPIC EDGES (gate O4_ANISO_EDGES): chained ROUTES (meter polylines)
    # for the spine-arc decomposition, so the standalone grade TEST uses the SAME
    # anisotropic budget the solver built to (else a curve the solver arc-credited
    # would false-flag here).  Each centerline carries the builder's OWN route
    # binding when the sidecar provides it (identity, like build_context);
    # nearest-route-by-midpoint is only the legacy-sidecar fallback — it
    # mis-binds axes near junctions and the readers then bake different
    # anisotropic budgets for the same pair.  Gate OFF / no routes ⇒ ``routes``
    # empty, ``route_idx`` -1, isotropic (byte-ident).
    # index-preserving (axis ordinals are positional — see routes_m note)
    routes = [GG.RouteChain(pts=list(r)) for r in (routes_m or [])]
    if routes:
        for cl, ridx in zip(centerlines, axis_ridx):
            if ridx is not None:
                cl.route_idx = (int(ridx)
                                if 0 <= int(ridx) < len(routes) else -1)
                continue
            mx = 0.5 * (cl.pts[0][0] + cl.pts[-1][0])
            my = 0.5 * (cl.pts[0][1] + cl.pts[-1][1])
            best_i, best_d = -1, float("inf")
            for ri, r in enumerate(routes):
                _a, d, _f = GG._project(r, mx, my)
                if d < best_d:
                    best_d, best_i = d, ri
            cl.route_idx = best_i

    bld_keys = {nid for w in ways if w.tags.get("role") == "building"
                for nid in w.nids}

    # ── FRONTAGE VERTICES (owner ruling RULINGS 2026-08-21b) ────────────
    # The census half of the apron movement-surface population.  Same LAW
    # function and same soft-role set as ``grade_graph.build_context``
    # (``grade_law.frontage_vertex_keys`` / ``FRONTAGE_SOFT_ROLES``), read on
    # emitted node IDENTITY — never a proximity join — so the census and the
    # solver bake enumerate the same apron pairs.
    from harness.law_support import grade_law as _GL_F
    _soft_front_nids = {nid for w in ways
                        if w.tags.get("role") in _GL_F.FRONTAGE_SOFT_ROLES
                        for nid in w.nids}
    _bld_rings = [(w.nids[:-1] if (len(w.nids) > 1
                                   and w.nids[0] == w.nids[-1]) else w.nids)
                  for w in ways if w.tags.get("role") == "building"]
    frontage_keys = (_GL_F.frontage_vertex_keys(_bld_rings, _soft_front_nids)
                     if _soft_front_nids else set())

    rect_cap_at: dict = {}
    for w in ways:
        if w.tags.get("role") not in _SLOPING_RECT_OSM_ROLES:
            continue
        cap = _role_grade_limit(w, max_grade)
        if cap is None:
            continue
        for nid in w.nids:
            if rect_cap_at.get(nid, -1.0) < cap:
                rect_cap_at[nid] = cap

    def _inherited(shape):
        best = None
        for k in shape.keys:
            c = rect_cap_at.get(k)
            if c is not None and (best is None or c > best):
                best = c
        return best if best is not None else TAXI_MAX_GRADE

    # Taxi-ROUTE pavement zone (O4_APRON_ROUTE_CONTACT), mirroring
    # ``grade_graph.build_context``: an apron ring edge welded to a taxi-route
    # pavement is a contact ramp and earns the taxi cap in its climbing
    # direction.  This reader previously never built the zone, so it refused
    # contact budgets the solver lawfully granted (SPJC apron #188:
    # ring-adjacent 1.46 % flagged against the 1.17 % blend while the solver
    # graded the contact at 1.5 %).
    route_zone = None
    if GG.APRON_ROUTE_CONTACT:
        try:
            from shapely.geometry import Polygon as _RzPoly
            from shapely.ops import unary_union as _rz_union
            from shapely.prepared import prep as _rz_prep
            _route_polys = []
            for w in ways:
                if w.tags.get("role") not in (
                        "junction", "primary_parallel",
                        "secondary_parallel", "stub", "cross_connector"):
                    continue
                ring = [ll_to_m(*nodes[nid]) for nid in w.nids
                        if nid in nodes]
                if len(ring) >= 3:
                    _route_polys.append(_RzPoly(ring).buffer(0))
            if _route_polys:
                route_zone = _rz_prep(_rz_union(_route_polys)
                                      .buffer(GG._ROUTE_CONTACT_TOL_M))
        except Exception:
            route_zone = None

    # ── THE RUNWAY-STRIP KEEP-OUT (spec AMENDMENT A4.2; owner ruling
    # RULINGS 2026-08-21d, WIRED 2026-08-24) — the census half.
    # SAME LAW FUNCTION as the solver's (``grade_law.runway_strip_wall_
    # keepout_rings``, reached here through ``_runway_strip_keepout_rings``
    # over the EMITTED runway rings grouped by ref), so both readers
    # exclude the identical ground.  Neither side had it assigned before
    # today: the field was declared, documented and never filled.
    strip_keepout = None
    try:
        _sk_rings = _runway_strip_keepout_rings(ways, nodes, ll_to_m)
        if _sk_rings:
            from shapely.geometry import Polygon as _SkPoly
            from shapely.ops import unary_union as _sk_union
            from shapely.prepared import prep as _sk_prep
            _sk_block = _sk_union([_SkPoly(r) for r in _sk_rings
                                   if len(r) >= 3])
            if _sk_block is not None and not _sk_block.is_empty:
                strip_keepout = _sk_prep(_sk_block)
    except Exception:
        strip_keepout = None

    return GG.GradeContext(
        centerlines=centerlines,
        routes=routes,
        seam_keys=frozenset(seam_nids or ()),
        inherited_junction_cap=_inherited,
        building_keys=frozenset(bld_keys),
        frontage_keys=frozenset(frontage_keys),
        strip_keepout=strip_keepout,
        # ── THE BACK-EDGE ZONES (owner ruling RULINGS 2026-08-24) ────
        # The sidecar's ``interior_zones`` rings, already in this
        # reader's metre frame.  ``grade_graph`` owns the predicate for
        # BOTH readers (this context flows straight into
        # ``shape_constraints``), so the census cannot spell the
        # back-edge test differently from the bake — it does not spell
        # it at all.
        interior_zones=tuple(
            tuple((float(x), float(y)) for (x, y) in ring)
            for ring in (interior_zones_m or []) if len(ring) >= 3),
        corridor_lines=GG.centerline_geometries(centerlines),
        road_zone=road_zone,
        route_zone=route_zone,
        # EXACT-MESH sidecar: the solver's junction mesh, consumed 1:1
        # (emit-time ring repairs otherwise make this reader's Delaunay
        # differ from the one the solver graded to).
        mesh_edges_exact=(GG.MeshEdgesExact(mesh_edges_m)
                          if mesh_edges_m else None))


def _soft_grade_shape(w: "Way", role0: str, pts, pnids, holes=None):
    """The ``grade_graph.GradeShape`` for ONE soft airside ring.

    ``holes`` (RULINGS 2026-09-05ae(1)): the face's holes in the audit's
    metre frame (sidecar ``face_holes`` by ``shapeID``) — a chord crossing
    one is not a pair.  A patch without the key is judged as before.

    ONE construction, shared by both consumers inside
    :func:`iter_shape_grade_constraints` (the re-bake path and the
    baked path's ring-edge floor) — the law tags below must never
    differ between them.

    THE FAN-RAMP LAW (owner RULINGS 21f0980), the census half: the flag
    goes into the SAME ``GradeShape`` the solver builds, so both sides
    reach the zone cap through ONE function
    (``grade_graph._body_cap_unbounded``) rather than each carrying its
    own idea of where the ramp is.  A patch predating the law has no
    tag and is judged as before.
    """
    from harness.law_support import grade_graph as _GG
    # A JUNCTION THAT CARRIES A LETTER is priced at it (RULINGS
    # 2026-09-04q-2: a route-proximity junction inherits the code letter of
    # the taxi chain(s) it serves; the v2 emitter stamps ``code_letter`` on
    # the face).  v1 never stamps a letter on a junction (its solver keeps
    # the tighter rate and ``config.TAXI_GRADE_WIDTH_ROLES`` excludes it),
    # so a v1 patch still reaches the spine / inherited-cap branch below;
    # a stamped junction reads its own letter through the ONE cap function
    # (``grade_graph._body_cap_unbounded``) — the oracle prices the cap the
    # solver bound.
    taxi_law = (w.tags.get("o4_grade_law") == "taxi"
                or (role0 == "junction" and bool(w.tags.get("code_letter"))))
    return _GG.GradeShape(
        role=role0, ring=[(p[0], p[1]) for p in pts], keys=list(pnids),
        fan_ramp_zone=(w.tags.get("o4_grade_law") == _FAN_RAMP_LAW),
        adopts_apron_grade=(w.tags.get("o4_grade_law") == "apron"
                            and w.apron_portion_runs is None),
        adopts_taxi_grade=taxi_law,
        adopted_taxi_letter=(w.tags.get("code_letter") if taxi_law else None),
        lateral_cap=_lateral_cap_tag(w),
        holes=list(holes or ()))


def iter_shape_grade_constraints(
        ways: List[Way],
        nodes: Dict[str, Tuple[float, float]],
        ll_to_m,
        max_grade: float,
        seam_nids: Optional[set] = None,
        taxi_axes: Optional[list] = None,
        routes_ll: Optional[list] = None,
        mesh_edges_m: Optional[list] = None,
        crown_by_nid: Optional[Dict[str, float]] = None,
        crown_centerline_nids: Optional[set] = None,
        pair_caps_ll: Optional[list] = None,
        interior_zones_m: Optional[list] = None,
        face_holes_m: Optional[dict] = None,
        pad_relief_by_nid: Optional[Dict[str, float]] = None,
        road_frame_by_nid: Optional[Dict[str, tuple]] = None,
        ) -> "list[ShapePairConstraint]":
    """Yield every within-shape vertex-pair the grade check constrains.

    SINGLE SOURCE OF TRUTH for "which pairs are graded" — ``_check_within_shape``
    (the validator) and the feasibility oracle both consume this so the
    solver-target and the audit can never drift (W1 graph lockstep).  Encodes:
    triangle = all 3 edges; 4+ = mutually-visible pairs (apron/junction gated by
    ``_polygon_visibility``; convex rects all-pair) within the ROUTE-FIELD local
    window (ring edges always kept); per-axis junction/apron allowance with the
    cross-axis diagonal skip; seam-anchored pairs dropped (DEM controls); road-
    frontage and back-edge-ramp relaxed caps.

    "Ring edges always kept" binds the BAKED path too (R19-5): a soft shape
    with sidecar ``pair_caps`` coverage constrains the baked pairs AND every
    ring edge the bake missed, the latter at the law's own ring-only budget.
    The bake selects which BODY pairs were enforced; it never removes a
    physical boundary edge from the domain.
    """
    seam_nids = seam_nids or set()
    out: List[ShapePairConstraint] = []
    # ROAD-FRONTAGE zone (config.ROAD_FRONTAGE_TOL_M): an apron/junction
    # pair with BOTH endpoints welded to a service-road carve carries the
    # ROAD's 5 % law, not the shape's 1.5 % — the carve corners sit ON
    # the host ring, so the host's law would otherwise regulate the
    # road's own descent (CYXY road #30: the apron-ring frontage edge
    # read the road's drop as a 3.13 % apron violation; the squeeze is
    # hard-anchored, so no legal apron value exists).  VALIDATOR-ONLY:
    # the solver still solves at the strict cap (see config note).
    road_zone = None
    try:
        from shapely.geometry import Point as _FzPt, Polygon as _FzPoly
        from shapely.ops import unary_union as _fz_union
        from shapely.prepared import prep as _fz_prep
        _fz_polys = []
        for w in ways:
            if w.tags.get("role") not in _ROAD_FAMILY_ROLES:
                continue
            ring = [ll_to_m(*nodes[nid]) for nid in w.nids
                    if nid in nodes]
            if len(ring) >= 3:
                _fz_polys.append(_FzPoly(ring).buffer(0))
        if _fz_polys:
            road_zone = _fz_prep(
                _fz_union(_fz_polys).buffer(ROAD_FRONTAGE_TOL_M))
    except Exception:
        road_zone = None
    # THE LAW reader for soft airside shapes (apron / junction / service_junction):
    # build the shared grade context once and route every soft shape through
    # ``grade_graph.shape_constraints`` (→ ``grade_law.classify_pair``), so the
    # test selects the SAME within-shape pairs at the SAME base caps the solver
    # enforces.  The road-frontage / back-edge relaxations below stay a test-only
    # layer ON TOP (they only RELAX a cap).  Non-soft shapes (rects / runway /
    # terminal) keep their per-role all-pair handling further down.
    from harness.law_support import grade_graph as _GG
    # INDEX-PRESERVING: axis route ordinals index this list positionally, so a
    # degenerate route must keep its slot (never filter — that shifts every
    # later ordinal).  A <2-point route becomes a 2-point degenerate chain.
    routes_m = ([([(ll_to_m(la, lo)) for (la, lo) in pts] if pts
                  and len(pts) >= 2 else
                  [ll_to_m(*pts[0]), ll_to_m(*pts[0])] if pts else
                  [(0.0, 0.0), (0.0, 0.0)])
                 for pts in routes_ll]
                if routes_ll else None)
    _law_ctx = _grade_context_from_osm(ways, nodes, ll_to_m, taxi_axes,
                                       seam_nids, max_grade, road_zone=road_zone,
                                       routes_m=routes_m,
                                       mesh_edges_m=mesh_edges_m,
                                       interior_zones_m=interior_zones_m)
    # SPINE CROWN (part 30): per-nid designed drops (sidecar field);
    # every pair's law re-centres on grade_law.crown_pair_offset.
    from harness.law_support.grade_law import crown_pair_offset as _crown_off  # noqa: F401
    from harness.law_support.grade_law import (
        crown_pair_offset_clamped as _crown_off_clamped)
    # AN UNDECLARED CROWN ENDPOINT IS UNKNOWN, NOT ON THE RIDGE.  The tally
    # below ACCUMULATES across this builder's several calls per census and is
    # reset by ``run_checks`` — the one entry every law frame goes through —
    # so a reader that prints it after the run sees that run's whole count.
    crown_by_nid = crown_by_nid or {}
    crown_centerline_nids = crown_centerline_nids or set()
    # BAKED PAIR CAPS (sidecar ``pair_caps``, 2026-07-17): the exact pair
    # selection + metre allowances the solver's final projection enforced
    # (``verification.lockstep_pair_caps_ll``).  When a SOFT shape has
    # coverage, constrain exactly these pairs — re-baking from the
    # emitted ring diverges: post-projection vertex inserts shorten the
    # spans (tighter anisotropic credit than was lawfully enforced) and
    # the OSM-side context can select pairs the law-side bake never did.
    # ROW SHAPE (2026-08-21): ``[[la,lo],[la,lo],budget]`` grew a fourth
    # element, the FAMILY TAG (``grade_graph.edge_family_name``, spec
    # ``apron-within-shape-population`` §7).  Read POSITIONALLY so a patch
    # from either side of that change is consumed identically.
    _pair_cap_map: Dict[tuple, float] = {}
    for _entry in (pair_caps_ll or []):
        (_pla, _plo), (_plb, _plo2), _pcap = (
            _entry[0], _entry[1], _entry[2])
        _ka = (round(float(_pla), 7), round(float(_plo), 7))
        _kb = (round(float(_plb), 7), round(float(_plo2), 7))
        _pk = (min(_ka, _kb), max(_ka, _kb))
        _pcap = abs(float(_pcap))
        if _pk not in _pair_cap_map or _pcap < _pair_cap_map[_pk]:
            _pair_cap_map[_pk] = _pcap
    _SOFT_ROLES = _GG.SOFT_VISIBILITY_ROLES
    for w in ways:
        # DECLARED TERRAIN PLATES (spec docs/specs/
        # tunnel-trench-law-and-basin-floor-spec.md §1.2): a basin/tunnel
        # trench floor or rim plate is FLAT-BY-LAW TERRAIN whose
        # elevations the trench law set from the facility's own declared
        # floor and rim.  It carries no taxiway cap, so its within-shape
        # pairs price at None — the declared geometry, not the 1.5 %
        # fall-through this role reached only because it has no
        # ``ROLE_GRADE_LIMITS`` entry.  The plate stays fully visible to
        # the CROSS-SHAPE step law, which prices its contacts against the
        # facility's declared floor→rim drop (``_basin_declared_drop``) —
        # that is why this is not a ``ROLE_GRADE_LIMITS[role] = None``
        # entry, which would take it off the step checks too.
        if law_role(w) in _DECLARED_PLATE_ROLES:
            continue
        if _is_platform_collar(w):
            # unit-platform spec §1 (3) / §3 P20: the COLLAR is a declared
            # 1:3 bank under the building — never a within-shape pad pair;
            # its reading is ``platform_rim_relief``
            continue
        grade_cap = _role_grade_limit(w, max_grade)
        if grade_cap is None:
            continue  # skip ROLE_GRADE_LIMITS[role] is None
        pts: List[Tuple[float, float, float, bool]] = []
        pnids: List[str] = []
        for k, nid in enumerate(w.nids[:-1] if (len(w.nids) > 1
                                and w.nids[0] == w.nids[-1])
                                else w.nids):
            if nid not in nodes:
                continue
            lat, lon = nodes[nid]
            x, y = ll_to_m(lat, lon)
            e = w.elevs[k]
            if e is None:
                continue
            pts.append((x, y, e, nid in seam_nids))
            pnids.append(nid)
        n = len(pts)
        if n < 3:
            continue
        # ── SOFT airside shapes → THE LAW (one shared within-shape rule set) ──
        role0 = w.tags.get("role")
        # ── THE ROAD CROSS-SECTION (owner ruling RULINGS 2026-08-25g) ────
        # THIS RING'S OWN AXIS, once per way, through THE law's reader
        # (``grade_law.long_axis_of_points`` — the same function the
        # solver's ``shape_constraints`` and the lateral-contiguity
        # station walk read a road's direction with).  ``None`` for every
        # non-road way and with the law gated off, which is what makes
        # every branch below a no-op on those.
        _road_frame = road_frame_by_nid or {}
        _road_axis = None
        if _ROAD_XSECTION_LAW and law_role(w) in _ROAD_FAMILY_ROLES:
            _ax = _long_axis_of_points([(p[0], p[1]) for p in pts])
            _road_axis = _ax[0] if _ax else None

        def _xsec(ia: int, ib: int) -> bool:
            """Is the pair ``pts[ia] → pts[ib]`` this road's cross-section?"""
            if _road_axis is None:
                return False
            return _pair_is_transverse(_road_axis,
                                       pts[ib][0] - pts[ia][0],
                                       pts[ib][1] - pts[ia][1])

        _is_ramp_way = law_role(w) in _RAMP_ROLES
        _ramp_xy = [(q[0], q[1]) for q in pts] if _is_ramp_way else None

        def _ramp_span(ia: int, ib: int, d: float) -> float:
            """§34 (13) (1) A STRUCTURE RAMP IS GRADED ALONG ITS AXIS
            (Fable 2026-09-15; RULINGS 2026-09-15u; answers this lane's own
            r1 intent question).

            A ``tunnel_ramp`` is a ROUTE-family shape: its grade is read
            along its AXIS, exactly as §37 (7) reads the road family and
            09-05aa the taxi family, and never across the plan chord.  The
            axis needs no sidecar key here — a ramp face is a RIBBON whose
            ring walks the axis stations down one side and back up the
            other, so the walk around its own ring between two vertices IS
            the run between their stations (``ring_route_m``, ONE
            derivation with ``auto_patch_v2.verify.within``).

            MEASURED at LEMD (owner 15e item 5): ramp way −10853's worst
            pair fell 8.250 m over a **99.25 m plan chord** — 8.31 %, over
            the 8 % cap — where its own axis runs **143.5 m**: 5.75 %,
            inside the cap.  It reads ``max(chord, route)`` and a polyline
            between two of its own points is never shorter than the chord,
            so this can only RELAX; a ramp genuinely over cap along its
            axis still reports."""
            if not _is_ramp_way:
                return d
            return max(d, _ring_route_m(_ramp_xy, ia, ib))

        def _route_read(ia: int, ib: int, cap_l: float):
            """§37 (7) A ROAD PAIR IS PRICED ALONG THE ROUTE (owner RULINGS
            2026-09-13av; sidecar ``road_route_frame``).

            ``(cap, allowance, transverse)`` from the ONE reading the
            generator uses, ``"skip"`` for a pair the law does not make (a
            switchback's two branches, non-adjacent), or ``None`` where the
            patch publishes no frame for this pair — then the chord law
            below stands, exactly as before §37 (7).

            A RING EDGE IS ALWAYS PRICED (the R19-5 floor, and the
            generator's own rule): two ADJACENT ring vertices keep the
            chord reading even across a route boundary, so a way boundary
            mid-road can never leave a step unpriced.

            ``cap_l`` is THE WAY'S OWN longitudinal cap (``grade_cap``, the
            role's — ``constraints/roads.road_within_shape`` passes
            ``role_cap(...).longitudinal``), never the chain's pair cap.
            MEASURED (issue #609, SPJC round-5 pad roads): the chain had
            already tightened a chord-transverse pair to the cross-section
            cap and a pair with a pad-rim endpoint to the pad's 1 %, and fed
            to this reading as the LONGITUDINAL cap it priced the along-route
            half of a lawful 10 % ramp (13a (1)) at 1-2 %: 202 of SPJC's 298
            new ``road_cross_section`` rows and ~200 of its 236 new
            ``within_shape`` rows sat on pairs the solve's own row held.
            """
            if not _road_frame or law_role(w) not in _ROAD_FAMILY_ROLES:
                return None
            fa = _road_frame.get(pnids[ia])
            fb = _road_frame.get(pnids[ib])
            if fa is None or fb is None:
                return None
            cap_t = _road_xsection_cap(cap_l)
            _lt = _lateral_cap_t_tag(w)
            if _lt is not None:
                cap_t = min(cap_t, _lt)
            xi, yi = pts[ia][0], pts[ia][1]
            xj, yj = pts[ib][0], pts[ib][1]
            chord = math.hypot(xi - xj, yi - yj)
            read = _road_pair_reading_v2(cap_l, cap_t, fa, fb, chord)
            if read == "not_a_pair":
                adjacent = (abs(ia - ib) == 1
                            or {ia, ib} == {0, n - 1})
                return None if adjacent else "skip"
            if read == "no_frame":
                return None
            bound, transverse = read
            d = chord
            cap = bound / d if d > 0 else cap_l
            return cap, bound + _pair_quant_noise_m(w), bool(transverse)

        def _xsec_allowance(d: float, cap_l: float):
            """``(cap, allowance)`` for a CROSS-SECTION pair whose
            LONGITUDINAL cap is ``cap_l``.

            ``cap_l`` is the caller's — the law's own ``flat_cap()`` where
            the pair went through ``classify_pair``, the role cap on the
            sidecar-lockstep path where it did not.  It is never re-read
            from the role here: the cross-section cap is a pure function
            OF the longitudinal cap (``grade_law.road_cross_section_cap``,
            which is ``min``-shaped), so a pair the chain already
            tightened — a frontage chord at 1 % inside a road ring — keeps
            its own cap and is never LOOSENED to 2 % by this branch.

            THE BAKED BUDGET DOES NOT APPLY ACROSS A ROAD, and that is
            the whole of the 25g fix on this side.  Every other pair's
            allowance is ``max(baked, cap·dist)`` — "never TIGHTER than
            the flat cap" — because the baked budget is an anisotropic
            TRAVEL credit: a pair spanning a curve earns its along-route
            arc.  On a pair that runs ACROSS the road there is no travel
            to credit, and that ``max`` against the 8 % longitudinal cap
            is exactly why the 2 % cross-section limit was generated and
            never held (the KAFW N-1 population: 2-8 % transverse rows,
            under the chord cap, over the cross-section limit, priced by
            nothing).  So a cross-section pair is judged at ``cT·dist``
            plus the shape's own emit/weld quantization envelope — the
            same envelope every other family gets, no more and no less.
            """
            cap = _road_xsection_cap(cap_l)
            # §37 (1): LATERAL CONTIGUITY BINDS THE TRANSVERSE CAP ONLY.
            # The stricter contiguous class's cap reaches the census HERE
            # (``o4_grade_law_cap_t``) and nowhere else, so a road bound
            # to an apron beside it must not TEAR across its section while
            # its longitudinal profile stays the road's own 8 %.
            _lt = _lateral_cap_t_tag(w)
            if _lt is not None:
                cap = min(cap, _lt)
            return cap, cap * d + _pair_quant_noise_m(w)

        if role0 in _SOFT_ROLES and _pair_cap_map:
            # LOCKSTEP CONSUMPTION: constrain exactly the solver-baked
            # pairs of this ring (matched by rounded lat/lon endpoint
            # keys).  A ring with ZERO matches falls through to the
            # re-bake path below (no bake ⇒ old law).
            _llk = [(round(nodes[pnids[k]][0], 7),
                     round(nodes[pnids[k]][1], 7)) for k in range(n)]
            _matched = []
            for _ia in range(n):
                for _ib in range(_ia + 1, n):
                    _pk = (min(_llk[_ia], _llk[_ib]),
                           max(_llk[_ia], _llk[_ib]))
                    _cap_m = _pair_cap_map.get(_pk)
                    if _cap_m is not None:
                        _matched.append((_ia, _ib, _cap_m))
            if _matched:
                for (_ia, _ib, _cap_m) in _matched:
                    xi, yi, ei, _si = pts[_ia]
                    xj, yj, ej, _sj = pts[_ib]
                    d = math.hypot(xi - xj, yi - yj)
                    if d < 0.5:
                        continue
                    # Same envelope structure as _pair_grade_allowance:
                    # the baked budget, floored at the flat cap (the
                    # pair-law MAX), plus the shape's quantization
                    # noise.
                    _off, _unk = _crown_off_clamped(
                        crown_by_nid.get(pnids[_ia]),
                        crown_by_nid.get(pnids[_ib]), ei - ej)
                    if _unk:
                        _CROWN_UNKNOWN_PAIRS[w.tags.get("role") or "?"] += 1
                    _rr = _route_read(_ia, _ib, grade_cap)
                    if _rr == "skip":
                        continue                       # §37 (7): not a pair
                    if _rr is not None:
                        _pcap, _pallow, _tv = _rr
                    else:
                        _tv = _xsec(_ia, _ib)
                        if _tv:
                            _pcap, _pallow = _xsec_allowance(d, grade_cap)
                        else:
                            _pcap = grade_cap
                            _pallow = (max(_cap_m, grade_cap * d)
                                       + _pair_quant_noise_m(w))
                    out.append(ShapePairConstraint(
                        way=w, nid_a=pnids[_ia], nid_b=pnids[_ib],
                        xa=xi, ya=yi, ea=ei, xb=xj, yb=yj, eb=ej,
                        dist=d, cap=_pcap,
                        allowance=_pallow,
                        offset=_off, transverse_road=_tv))
                # ── RING-EDGE FLOOR (R19-5) ─────────────────────────
                # The bake is a PAIR SELECTION, not a domain: a vertex
                # absent from it (post-projection insert, weld) used to
                # take its whole ring edge out of the constrained-pair
                # domain, so the census carried NO ROW for it however
                # steep it was — this docstring's "ring edges always
                # kept" was false exactly here.  Measured on the owner's
                # 2026-08-12 HECA artifact: 628 ring edges of graded
                # soft shapes silently unconstrained, including apron
                # -10629's 148.4 % over 8.49 m and 55.6 % over 22.39 m.
                # The physical boundary edge is the one pair no
                # selection may remove, so every ring edge the bake
                # missed is re-added at THE LAW's own budget — the
                # ring-only ``shape_constraints`` pass, the same
                # ``classify_pair`` the no-bake path below uses (its
                # seam / min-distance / relaxation rulings therefore
                # still decide; only the bake's silent subtraction is
                # gone).
                _mk = {(min(_ia, _ib), max(_ia, _ib))
                       for (_ia, _ib, _c) in _matched}
                _ring_gs = _soft_grade_shape(
                    w, role0, pts, pnids,
                    (face_holes_m or {}).get(str(w.tags.get("shapeID"))))
                _idx = {pnids[k]: k for k in range(n)}
                for (ka, kb, cap) in _GG.shape_constraints(
                        _ring_gs, _law_ctx, ring_only=True).edges:
                    ia = _idx.get(ka)
                    ib = _idx.get(kb)
                    if ia is None or ib is None:
                        continue
                    if (min(ia, ib), max(ia, ib)) in _mk:
                        continue
                    xi, yi, ei, _si = pts[ia]
                    xj, yj, ej, _sj = pts[ib]
                    d = math.hypot(xi - xj, yi - yj)
                    if d < 0.5:
                        continue
                    _off, _unk = _crown_off_clamped(
                        crown_by_nid.get(pnids[ia]),
                        crown_by_nid.get(pnids[ib]), ei - ej)
                    if _unk:
                        _CROWN_UNKNOWN_PAIRS[w.tags.get("role") or "?"] += 1
                    # §34 (13) (1) A STRUCTURE RAMP IS GRADED ALONG ITS AXIS
                    # (Fable 2026-09-15; RULINGS 2026-09-15u): the SPAN is the
                    # ring walk, the cap the ramp's own.  Applied before the road
                    # reading, which returns None for a non-road role anyway.
                    d = _ramp_span(ia, ib, d)
                    _rr = _route_read(ia, ib, grade_cap)
                    if _rr == "skip":
                        continue                       # §37 (7): not a pair
                    if _rr is not None:
                        _pcap, _pallow, _tv = _rr
                    else:
                        _tv = _xsec(ia, ib)
                        if _tv:
                            _pcap, _pallow = _xsec_allowance(d, cap.flat_cap())
                        else:
                            _pcap = cap.flat_cap()
                            _pallow = _pair_grade_allowance(cap, d, w)
                    out.append(ShapePairConstraint(
                        way=w, nid_a=pnids[ia], nid_b=pnids[ib],
                        xa=xi, ya=yi, ea=ei, xb=xj, yb=yj, eb=ej,
                        dist=d, cap=_pcap,
                        allowance=_pallow,
                        offset=_off, transverse_road=_tv))
                continue
        if role0 in _SOFT_ROLES:
            gs = _soft_grade_shape(
                w, role0, pts, pnids,
                (face_holes_m or {}).get(str(w.tags.get("shapeID"))))
            # THE CENSUS is one of the two readers Amendment 1 names for
            # the road PATH METRIC (the other is the emitter's chord
            # limiter); the SOLVE keeps the euclidean chord, which is the
            # stricter of the two.
            sc = _GG.shape_constraints(gs, _law_ctx, road_path_metric=True)
            idx = {pnids[k]: k for k in range(n)}
            for (ka, kb, cap) in sc.edges:
                ia = idx.get(ka)
                ib = idx.get(kb)
                if ia is None or ib is None:
                    continue
                xi, yi, ei, _si = pts[ia]
                xj, yj, ej, _sj = pts[ib]
                d = math.hypot(xi - xj, yi - yj)
                if d < 0.5:
                    continue
                # ``cap`` comes ENTIRELY from the shared law (incl. the road-
                # frontage relaxation).  No test-only back-edge relaxation: the
                # live model (TAXI_SLACK_TERMINALS) regulates the apron strictly
                # and the back-edge-ramp model it superseded is gone — a steep
                # building-facing apron pair is a real solver failure to flag.
                _off, _unk = _crown_off_clamped(
                    crown_by_nid.get(pnids[ia]), crown_by_nid.get(pnids[ib]),
                    ei - ej)
                if _unk:
                    _CROWN_UNKNOWN_PAIRS[w.tags.get("role") or "?"] += 1
                # §34 (13) (1) A STRUCTURE RAMP IS GRADED ALONG ITS AXIS
                # (Fable 2026-09-15; RULINGS 2026-09-15u): the SPAN is the
                # ring walk, the cap the ramp's own.  Applied before the road
                # reading, which returns None for a non-road role anyway.
                d = _ramp_span(ia, ib, d)
                _rr = _route_read(ia, ib, grade_cap)
                if _rr == "skip":
                    continue                           # §37 (7): not a pair
                if _rr is not None:
                    _pcap, _pallow, _tv = _rr
                else:
                    _tv = _xsec(ia, ib)
                    if _tv:
                        _pcap, _pallow = _xsec_allowance(d, cap.flat_cap())
                    else:
                        _pcap = cap.flat_cap()
                        _pallow = _pair_grade_allowance(cap, d, w)
                out.append(ShapePairConstraint(
                    way=w, nid_a=pnids[ia], nid_b=pnids[ib],
                    xa=xi, ya=yi, ea=ei, xb=xj, yb=yj, eb=ej,
                    dist=d, cap=_pcap,
                    allowance=_pallow,
                    offset=_off, transverse_road=_tv))
            continue
        # PLANE shapes (rects / runway / terminal) → the SAME law: all vertex
        # pairs at the role cap, via grade_graph.plane_constraints (the single
        # rule source for every shape).  classify_pair owns the seam skip, the
        # min-pair-distance and the road-carve relaxation, so the old per-axis /
        # triangle / visibility branches here are gone.
        # ``o4_single_poly`` marks a DE-SEGMENTED runway ring so
        # ``plane_constraints`` scopes its within-shape pairs to LATERAL +
        # same/adjacent-station (user ruling 2026-07-08); a segmented rect
        # carries no marker and keeps its full all-pair check.
        gs = _GG.GradeShape(role=role0, ring=[(p[0], p[1]) for p in pts],
                            keys=list(pnids),
                            single_poly=(w.tags.get("o4_single_poly") == "1"))
        sc = _GG.plane_constraints(gs, _law_ctx, grade_cap)
        idx = {pnids[k]: k for k in range(n)}
        _is_runway = role0 in ("runway", "runway_crossing")
        # #2099 G4 C: a LOT's chord that leaves its face is not a pair --
        # the generator's own predicate (``constraints/roads.lot_chords_outside``)
        _outside = _lot_chords_outside(
            role0, gs.ring, (face_holes_m or {}).get(str(w.tags.get("shapeID"))) or [])
        for (ka, kb, capp) in sc.edges:
            ia = idx.get(ka)
            ib = idx.get(kb)
            if ia is None or ib is None:
                continue
            if _outside and (min(ia, ib), max(ia, ib)) in _outside:
                continue
            # CROWN CENTERLINE skip (Phase 0 hotfix): a runway pair touching a
            # crown-centerline node lies on the ridge — its longitudinal grade
            # is the SPINE PROFILE check's domain and its lateral crown is
            # sub-cap by design; a cross-station diagonal to it conflates the
            # two.  Same exemption class as the crown_spine breakline.
            if _is_runway and (ka in crown_centerline_nids
                               or kb in crown_centerline_nids):
                continue
            xi, yi, ei, _sa = pts[ia]
            xj, yj, ej, _sb = pts[ib]
            d = math.hypot(xi - xj, yi - yj)
            # §34 (13) (1) A STRUCTURE RAMP IS GRADED ALONG ITS AXIS
            # (Fable 2026-09-15; RULINGS 2026-09-15u).  A `tunnel_ramp`
            # ring reaches the census through the PLANE branch, so the
            # span is taken here too — one helper, every branch.
            d = _ramp_span(ia, ib, d)
            _off, _unk = _crown_off_clamped(
                crown_by_nid.get(pnids[ia]), crown_by_nid.get(pnids[ib]),
                ei - ej)
            if _unk:
                _CROWN_UNKNOWN_PAIRS[w.tags.get("role") or "?"] += 1
            out.append(ShapePairConstraint(
                way=w, nid_a=pnids[ia], nid_b=pnids[ib],
                xa=xi, ya=yi, ea=ei, xb=xj, yb=yj, eb=ej,
                dist=d, cap=capp.flat_cap(),
                allowance=_pair_grade_allowance(capp, d, w),
                offset=_off))
    # CAP BY EDGE PORTION (owner RULINGS 2026-09-04t-2): a pair inside one
    # LONG shared-apron run of a marked way holds the apron cap — a
    # TIGHTENING only (``min``), so every other law the pair already met
    # (frontage, seam, cross-section) still binds.
    from harness.law_support.grade_law import Allowance as _Allow
    _apron_allow = _Allow.flat(_APRON_MAX_GRADE)
    for k, c in enumerate(out):
        if c.cap > _APRON_MAX_GRADE and _apron_portion_pair(c.way, c.nid_a, c.nid_b):
            out[k] = dataclasses.replace(
                c, cap=_APRON_MAX_GRADE,
                allowance=min(c.allowance,
                              _pair_grade_allowance(_apron_allow, c.dist, c.way)))
    # THE PAD'S RELIEF TARGET (owner RULINGS 2026-09-11j / 11l (2); spec
    # §11a (2)/(4)), applied at the ONE derivation site so no family has
    # its own copy: a pair whose BOTH endpoints carry a published relief
    # offset is DESIGNED to differ by ``off_a - off_b`` — the pad is one
    # pad with one level, and its flatness is read on that LEVEL PLANE
    # (``verify/pads._pad_points`` subtracts exactly this).  The crown
    # offset and the pad offset never meet (a crown is a runway field, a
    # pad is a rigid ``building`` ring), so this REPLACES nothing: a pair
    # with no published offsets keeps the offset it already had, which is
    # what a patch without the key reads.
    if pad_relief_by_nid:
        for k, c in enumerate(out):
            oa = pad_relief_by_nid.get(c.nid_a)
            ob = pad_relief_by_nid.get(c.nid_b)
            if oa is None or ob is None or oa == ob:
                continue
            out[k] = dataclasses.replace(c, offset=c.offset + (oa - ob))
    return out


def _runway_end_profile_law():
    """The v2 :class:`law.tables.EndProfile` for the run's active ruleset
    — ONE derivation with the generator and the in-build verify reader
    (``auto_patch_v2.verify.strips.runway_end_skirt``)."""
    from auto_patch_v2.law import Law
    from auto_patch_v2.law.tables import runway_end_profile
    law = Law.load(ruleset=str(_ACTIVE_RULESET or _DEFAULT_RULESET).lower())
    return law, runway_end_profile


def _check_runway_end_skirt_edges(ways: List[Way],
                                  nodes: Dict[str, Tuple[float, float]],
                                  ll_to_m,
                                  runway_axes_ll: Optional[list] = None,
                                  road_cap_governs_ll: Optional[list] = None,
                                  end_profile_yields_ll: Optional[list] = None,
                                  natural_shore_ll: Optional[list] = None
                                  ) -> List[Violation]:
    """THE GROUND BEYOND A RUNWAY END, as v2 emits it (owner RULINGS
    2026-10-12q (1) (d); #620): every ``graded_strip`` ring in a runway's
    END corridor (``_runway_strip_groups`` rings 1 and 2) against the
    ruleset's runway-end profile (``auto_patch_v2.law.tables.
    runway_end_profile``; verify twin ``auto_patch_v2.verify.strips.
    runway_end_skirt``, the same helpers ``end_excess_m`` /
    ``end_chord_foot``):

    * along-axis ring PAIRS by the profile's increment between their
      stations beyond the end — falling at most the strip's cap over the
      strip's end length (ICAO) or the near-end cap (FAA), the skirt's
      5 % beyond; rising at most the take-off climb surface;
    * every end-band vertex by the CHORD from the runway's end edge at its
      own plan distance (the §35 corner rule: nearest point, ``t``
      clamped);
    * the FAA grade-change rate over three stations where the authority
      states one (``rate_provisional`` false).

    THE FRAME IS THE RUNWAY'S SLAB where the sidecar publishes it
    (``runway_axes`` with the two overruns; ``verify.strips.
    published_slabs``) — the generator's own end, never a fit to the
    runway-role rings, which a shoulder beyond the end lengthens (KASE 15:
    a 60 m paved pad, every station read 60 m short).  A patch without
    the key reads on the fitted axis as before.

    Until this ruling the family read ``runway_end_skirt`` rings v2 never
    emitted and judged nothing (the "0 rows judged" of #620)."""
    if _runway_axis_and_width is None:
        return []
    # THE ENGINE'S METRIC (``_engine_metric``): the profile's bounds are
    # functions of plan distance; the rows' points go back at the end
    ll_to_m, to_census = _engine_metric(ll_to_m)
    from auto_patch_v2.verify.no_step import rate_breaches
    from auto_patch_v2.constraints.strips import (end_transect_foot,
                                                  end_transect_pairs)
    from auto_patch_v2.verify.runway_witness import published_status
    from auto_patch_v2.verify.strips import (end_chord_foot, end_excess_m,
                                             end_exempt_geometry, published_slabs)
    from shapely.geometry import Point as _Pt
    slabs = published_slabs(runway_axes_ll, ll_to_m)
    law, profile_of = _runway_end_profile_law()
    from auto_patch_v2.law.tables import end_profile_noise_m
    q = end_profile_noise_m(law, reader=True)
    # ROAD CAP GOVERNS (owner RULINGS 2026-10-02ag (2)): a node under a
    # mapped-road ribbon is the road's; the family reads no row on it
    # (the published set — ``verify.strips.runway_end_skirt``'s reading)
    # ... and the end-area lip of non-runway pavement (RULINGS 2026-10-15j):
    # ONE exemption with the generator and verify (``end_exempt_geometry``)
    cap_geom = end_exempt_geometry(road_cap_governs_ll, end_profile_yields_ll,
                                   ll_to_m, law, natural_shore_ll)

    def road(pt) -> bool:
        return cap_geom is not None and cap_geom.covers(_Pt(pt[0], pt[1]))
    qc = law.tables.emit.instrument.coarse_noise_m
    ident = law.tables.emit.identity.min_distinct_spacing_m
    pavement_nids: set = set()
    for w in ways:
        if w.role in _STRIP_PAVEMENT_ROLES:
            pavement_nids.update(w.nids)
    # the runway END EDGES per ref, in the group's own axis frame
    rw_pts: Dict[str, list] = {}
    rw_edges: Dict[str, list] = {}
    for w in ways:
        if w.role != "runway":
            continue
        nn = w.nids[:-1] if len(w.nids) > 1 and w.nids[0] == w.nids[-1] else w.nids
        pts = [(ll_to_m(*nodes[n]), (w.elevs[k] if k < len(w.elevs) else None))
               for k, n in enumerate(nn) if n in nodes]
        rw_pts.setdefault(w.ref or w.wid, []).extend(p for p, _z in pts)
        rw_edges.setdefault(w.ref or w.wid, []).extend(
            (pts[i][0], pts[i][1], pts[(i + 1) % len(pts)][0], pts[(i + 1) % len(pts)][1])
            for i in range(len(pts)) if len(pts) >= 2)
    end_edges_by_ref: Dict[str, tuple] = {}
    groups: List[tuple] = []
    for ref, pts in rw_pts.items():
        ax = slabs.get(ref) or (_runway_axis_and_width(pts) if len(pts) >= 3 else None)
        if ax is None:
            continue
        grp = _strip_group_of_axis(ax, ll_to_m)
        if grp is None:
            continue
        groups.append((ref,) + grp)
        (ax0, ay0), (bx0, by0), _w = ax
        L = math.hypot(bx0 - ax0, by0 - ay0)
        ux, uy = (bx0 - ax0) / L, (by0 - ay0) / L
        edges = []
        for pa, za, pb, zb in rw_edges.get(ref, ()):
            if za is None or zb is None:
                continue
            sa = (pa[0] - ax0) * ux + (pa[1] - ay0) * uy
            sb = (pb[0] - ax0) * ux + (pb[1] - ay0) * uy
            for end, s0 in ((1, 0.0), (2, L)):
                if abs(sa - s0) <= ident and abs(sb - s0) <= ident:
                    edges.append((pa, float(za), pb, float(zb), end))
        end_edges_by_ref[ref] = ((ax0, ay0), (ux, uy), L, edges)
    out: List[Violation] = []
    seen: set = set()
    strip_ways = []

    def _dt(pt, a0, u, L, ring_idx):
        s_ = (pt[0] - a0[0]) * u[0] + (pt[1] - a0[1]) * u[1]
        return ((-s_ if ring_idx == 1 else s_ - L),
                -(pt[0] - a0[0]) * u[1] + (pt[1] - a0[1]) * u[0])

    for w in ways:
        if w.role != _STRIP_LONGITUDINAL_ROLE:
            continue
        closed = len(w.nids) > 1 and w.nids[0] == w.nids[-1]
        nn = w.nids[:-1] if closed else w.nids
        pts, zs = [], []
        ok = True
        for k, nid in enumerate(nn):
            if nid not in nodes:
                ok = False
                break
            pts.append(ll_to_m(*nodes[nid]))
            zs.append(w.elevs[k] if k < len(w.elevs) else None)
        if not ok or len(pts) < 2:
            continue
        strip_ways.append((w, closed, nn, pts, zs))
    # the TRANSECT pairs (``auto_patch_v2.constraints.strips.end_transect_
    # pairs``): every end-band node against the nearest node inward on
    # its own line, across every strip way
    from auto_patch_v2.verify.runway_witness import published_end_profiles

    def _profiles(ref, code, letter):
        """Each END's profile (RULINGS 2026-10-15m (1): the FAA approach
        surface by the end's published class and displaced length), keyed
        by corridor ring — ``verify.strips.runway_end_skirt``'s reading."""
        ins = published_status(runway_axes_ll, ref)
        fr = end_edges_by_ref.get(ref)
        if fr is None:
            one = profile_of(law, code, letter, ins)
            return {1: one, 2: one}
        (x0, y0), (vx, vy), LL, _e = fr
        return dict(zip((1, 2), published_end_profiles(
            law, runway_axes_ll, ref, (x0, y0), (x0 + vx * LL, y0 + vy * LL),
            ll_to_m, code, letter, ins)))

    for ref, rings, axis, code, length, letter in groups:
        profs = _profiles(ref, code, letter)
        ux, uy = axis
        frame = end_edges_by_ref.get(ref)
        if frame is None:
            continue
        a0, u, L, _edges = frame
        for ring_idx in (1, 2):
            prof = profs[ring_idx]
            st: Dict[str, tuple] = {}
            for w, closed, nn, pts, zs in strip_ways:
                for k, nid in enumerate(nn):
                    if zs[k] is None or nid in pavement_nids or nid in st:
                        continue
                    x, y = pts[k]
                    if not _strip_station_inside(x, y, rings[ring_idx]) or road((x, y)):
                        continue
                    s_ = (x - a0[0]) * u[0] + (y - a0[1]) * u[1]
                    d = max(0.0, -s_) if ring_idx == 1 else max(0.0, s_ - L)
                    if d <= 0.0:
                        continue
                    t = -(x - a0[0]) * u[1] + (y - a0[1]) * u[0]
                    st[nid] = (d, t, float(zs[k]), (x, y), w)
            for ni, no in end_transect_pairs([(n, v[0], v[1]) for n, v in st.items()], ident):
                site = _site_key(st[ni][3], st[no][3])
                if site in seen:
                    continue
                seen.add(site)
                allow = max(_pair_quant_noise_m(st[no][4]), q)
                ex = end_excess_m(prof, st[ni][0], st[no][0], st[ni][2], st[no][2], allow)
                if ex <= 0.0:
                    continue
                ds = st[no][0] - st[ni][0]
                out.append(Violation(
                    grade_pct=100.0 * (st[no][2] - st[ni][2]) / ds, excess_pct=100.0 * ex / ds,
                    distance_m=ds, de_m=abs(st[no][2] - st[ni][2]),
                    way_a=st[ni][4], way_b=st[no][4], pt_a=st[ni][3], pt_b=st[no][3],
                    elev_a=st[ni][2], elev_b=st[no][2],
                    cap_pct=100.0 * prof.down_cap_at(st[no][0])))
            # the TRANSECT FEET (``end_transect_foot``): the ground behind
            # runway pavement that continues past the end, against that
            # pavement's far edge on the node's own line
            pedges = []
            for pa, za, pb, zb in rw_edges.get(ref, ()):
                if za is None or zb is None:
                    continue
                ea, eb = _dt(pa, a0, u, L, ring_idx), _dt(pb, a0, u, L, ring_idx)
                if max(ea[0], eb[0]) > 0.0:
                    pedges.append((ea, eb, float(za), float(zb)))
            for nid, (d, t, z, xy, w) in st.items():
                hit = end_transect_foot(d, t, [(e[0], e[1]) for e in pedges], ident)
                if hit is None:
                    continue
                k, tau, de = hit
                zf = pedges[k][2] + tau * (pedges[k][3] - pedges[k][2])
                ex = end_excess_m(prof, de, d, zf, z, max(_pair_quant_noise_m(w), q))
                if ex <= 0.0:
                    continue
                out.append(Violation(
                    grade_pct=100.0 * (z - zf) / (d - de), excess_pct=100.0 * ex / (d - de),
                    distance_m=d - de, de_m=abs(z - zf), way_a=w, way_b=w,
                    pt_a=xy, pt_b=xy, elev_a=zf, elev_b=z,
                    cap_pct=100.0 * prof.down_cap_at(d)))
    for w, closed, nn, pts, zs in strip_ways:
        allow = max(_pair_quant_noise_m(w), q)
        for ref, rings, axis, code, length, letter in groups:
            profs = _profiles(ref, code, letter)
            prof = profs[1]
            ux, uy = axis
            frame = end_edges_by_ref.get(ref)
            for ring_idx in (1, 2):
                if ring_idx >= len(rings):
                    continue
                prof = profs[ring_idx]
                ring = rings[ring_idx]
                inside = [_strip_station_inside(px, py, ring) for px, py in pts]
                if not any(inside):
                    continue
                if frame is None:
                    continue

                def beyond(p, _a0=frame[0], _u=frame[1], _L=frame[2], _r=ring_idx):
                    s = (p[0] - _a0[0]) * _u[0] + (p[1] - _a0[1]) * _u[1]
                    return max(0.0, -s) if _r == 1 else max(0.0, s - _L)
                for run in _strip_station_runs(pts, axis, inside, closed):
                    for a, b in zip(run, run[1:]):
                        if zs[a] is None or zs[b] is None:
                            continue
                        ds = abs((pts[b][0] - pts[a][0]) * ux + (pts[b][1] - pts[a][1]) * uy)
                        if ds < 1.0 or road(pts[a]) or road(pts[b]) \
                                or (nn[a] in pavement_nids and nn[b] in pavement_nids):
                            continue      # two pavement nodes: that pavement's own
                        site = _site_key(pts[a], pts[b])
                        if site in seen:
                            continue
                        seen.add(site)
                        da, db = beyond(pts[a]), beyond(pts[b])
                        (i, o) = (a, b) if da <= db else (b, a)
                        ex = end_excess_m(prof, min(da, db), max(da, db),
                                          float(zs[i]), float(zs[o]), allow)
                        if ex <= 0.0:
                            continue
                        dz = abs(float(zs[b]) - float(zs[a]))
                        out.append(Violation(
                            grade_pct=100.0 * dz / ds, excess_pct=100.0 * ex / ds,
                            distance_m=ds, de_m=dz, way_a=w, way_b=w,
                            pt_a=pts[a], pt_b=pts[b],
                            elev_a=float(zs[a]), elev_b=float(zs[b]),
                            cap_pct=100.0 * prof.down_cap_at(max(da, db))))
                    if prof.rate is not None and len(run) >= 3 \
                            and all(zs[k] is not None for k in run):
                        spts = [(pts[k][0] * ux + pts[k][1] * uy, 0.0) for k in run]
                        szs = [float(zs[k]) for k in run]
                        for a, b, c, change, _al, dp, dn in rate_breaches(
                                spts, szs, False, prof.rate, qc,
                                law.tables.emit.materiality.grade):
                            A, B, C = run[a], run[b], run[c]
                            site = ("rate",) + _site_key(pts[A], pts[B], pts[C])
                            if site in seen or any(nn[k] in pavement_nids or road(pts[k])
                                                   for k in (A, B, C)):
                                continue      # a pavement station, or one another law levels
                            seen.add(site)
                            out.append(Violation(
                                grade_pct=100.0 * change, excess_pct=100.0 * change,
                                distance_m=dp + dn,
                                de_m=abs(float(zs[C]) - float(zs[A])),
                                way_a=w, way_b=w, pt_a=pts[A], pt_b=pts[C],
                                elev_a=float(zs[A]), elev_b=float(zs[C])))
                a0, u, L, edges = frame
                if not edges:
                    continue
                for k in range(len(pts)):
                    if zs[k] is None or nn[k] in pavement_nids or not inside[k] \
                            or road(pts[k]):
                        continue
                    x, y = pts[k]
                    foot = end_chord_foot(
                        x, y, edges,
                        lambda end, px, py: _strip_station_inside(px, py, rings[end]))
                    if foot is None or foot[0] < 1.0:
                        continue
                    d, zf, _end = foot
                    prof = profs.get(_end, prof)
                    site = ("chord",) + _site_key(pts[k])
                    if site in seen:
                        continue
                    seen.add(site)
                    ex = end_excess_m(prof, 0.0, d, zf, float(zs[k]), allow)
                    if ex <= 0.0:
                        continue
                    out.append(Violation(
                        grade_pct=100.0 * (float(zs[k]) - zf) / d,
                        excess_pct=100.0 * ex / d, distance_m=d,
                        de_m=abs(float(zs[k]) - zf), way_a=w, way_b=w,
                        pt_a=pts[k], pt_b=pts[k], elev_a=zf, elev_b=float(zs[k]),
                        cap_pct=100.0 * prof.down_cap_at(d)))
    for v in out:
        v.pt_a, v.pt_b = to_census(v.pt_a), to_census(v.pt_b)
    out.sort(key=lambda v: -abs(v.excess_pct))
    return out


def _check_adjacent_ground_edges(ways: List[Way],
                                 nodes: Dict[str, Tuple[float, float]],
                                 ll_to_m) -> List[Violation]:
    """DEM-free TEAR sentinel on the EMITTED patch: an ``adjacent_ground``
    graded-strip must not carry a near-vertical SUB-METRE edge (a clip /
    weld discontinuity — the epsilon-wedge corruption class).

    Why not a corridor-grade check (the skirt's approach).  The runway-end
    skirt is a fill-ONLY ramp with a single bounded down-grade, so its
    OSM-side reader can flag any over-steep edge that is not a lawful DEM
    lift-peak (``_check_runway_end_skirt_edges``).  A LATERAL band is a
    two-directional corridor whose FILL rides ``max(floor, DEM)`` and whose
    CUT rides the ceiling: it lawfully follows terrain UP a bump (a peak)
    AND down a pit (a valley) AND along a monotonic hillside — DEM-free NONE
    of those are distinguishable from a real over-steep edge, so a
    corridor-grade check false-flags every terrain-riding band edge
    (measured: ~200-1100 at CYXY/HECA, nearly all lawful).  The DEM-aware
    corridor law — coverage + floor/ceiling — is
    ``verification.check_adjacent_ground`` (the authoritative reader); the
    ONE thing a DEM-free reader CAN prove wrong here is a TEAR: a band edge
    far shorter than the emitter's station step carrying an altitude jump no
    lawful graded slope produces, i.e. a vertical face the clip/weld
    introduced.  Real band edges span ~one station step (5 m) or the
    pavement gap (~1 m); a sub-gap edge with a metre-plus jump is a tear.

    Returns ``Violation`` rows (``grade_pct`` = the tear's near-vertical
    grade), worst-jump first — the LATERAL twin of
    ``_check_runway_end_skirt_edges``, narrowed to what DEM-free is sound."""
    from auto_patch.config import CLEARANCE_STATION_STEP_M
    # A lawful band edge spans ~a station step; anything under a fifth of it
    # is a clip sliver, not a graded row.  A jump exceeding this over so
    # short a span is a vertical face (> ~100 % grade) — no lawful ≤5 %
    # corridor slope reaches it.
    tear_max_edge_m = 0.2 * CLEARANCE_STATION_STEP_M      # 1.0 m
    tear_min_jump_m = 1.0

    # WALL-SPANNED EXEMPTION (no-stacked-nodes unit, 2026-07-19): a
    # strip edge whose BOTH endpoints a ``retaining_wall`` way
    # references is the side of a deliberate wall wedge (the strip
    # retreat's end taper) — the face fills the jump; it is not a bare
    # clip tear.  Same reading as the strip-SEAM check's exemption.
    wall_nid_ways: Dict[str, set] = defaultdict(set)
    for wi, w in enumerate(ways):
        if w.tags.get("role") == "retaining_wall":
            for nid in w.nids:
                wall_nid_ways[nid].add(wi)

    out: List[Violation] = []
    for w in ways:
        if w.ref != "adjacent_ground":
            continue
        ring = w.nids
        for i in range(len(ring) - 1):
            nid_a, nid_b = ring[i], ring[i + 1]
            if nid_a not in nodes or nid_b not in nodes:
                continue
            ea = w.elevs[i] if i < len(w.elevs) else None
            eb = w.elevs[i + 1] if i + 1 < len(w.elevs) else None
            if ea is None or eb is None:
                continue
            xa, ya = ll_to_m(*nodes[nid_a])
            xb, yb = ll_to_m(*nodes[nid_b])
            dist = math.hypot(xb - xa, yb - ya)
            de = abs(float(ea) - float(eb))
            if not (dist < tear_max_edge_m and de > tear_min_jump_m):
                continue
            if wall_nid_ways.get(nid_a, set()) & wall_nid_ways.get(
                    nid_b, set()):
                continue  # side of a deliberate retaining_wall wedge
            grade = de / dist if dist > 1e-9 else float("inf")
            out.append(Violation(
                grade_pct=grade * 100,
                excess_pct=grade * 100,
                distance_m=dist,
                de_m=de,
                way_a=w, way_b=w,
                pt_a=(xa, ya), pt_b=(xb, yb),
                elev_a=float(ea), elev_b=float(eb)))
    out.sort(key=lambda v: -v.de_m)
    return out


# ── THE ADJACENT-GROUND WITHIN-FACE STEP (spec §34 (4)) ───────────
#: The family key of the within-face welded step on a v2 adjacent-ground
#: face (``planar/zones.py``'s ``adjacent_ground:*`` refs).
ADJACENT_GROUND_STEP_FAMILY = "adjacent_ground_step"


def _check_adjacent_ground_steps(ways: List[Way],
                                 nodes: Dict[str, Tuple[float, float]],
                                 ll_to_m, min_step_m: float,
                                 cliff_grade: float,
                                 declared_walls: "Optional[DeclaredWallSteps]" = None
                                 ) -> List[Violation]:
    """ZONES YIELD TO ROADS (spec §34 (4); Fable 2026-09-13i, RULINGS
    2026-09-13i item 8): the WELDED step INSIDE one ``adjacent_ground:*``
    face.

    The gap this closes, measured on LEMD 1.0.325: node −8236 of
    ``adjacent_ground:...:zone2#2`` stands at 615.89 against 613.54 on its
    own welded neighbour 1.5 m away — a 1.73 m step over 1.5 m where a
    mapped road (OSM −6289) the classifier gave no cell runs through the
    band.  NO family priced it: ``graded_strip`` carries no within-shape
    cap (it traces a lawful bound, it is not a value surface),
    ``adjacent_ground_tear`` fires only under a 1.0 m edge, and
    ``strip_seam_tear`` is the CROSS-shape twin — the two nodes are the
    SAME way's.  So the band could hold its designed level over a road's
    own ground and the census read zero.

    The reading is the cockpit's own, in ONE step: a consecutive welded
    pair of an adjacent-ground ring is a row when its |Δalt| exceeds
    ``min_step_m`` (``[cockpit] visual_m``, 0.5) AND its implied grade
    exceeds ``cliff_grade`` (§31 (7), resolved from the design surface's
    bank slope) — a CUT or a RISE, not ground.  The cliff term is not
    optional tidying: an adjacent-ground band lawfully drapes a hillside,
    and reading every half-metre welded step without it counts the drape
    (measured CYXY: 296 rows, of which the cliff keeps the real ones).
    §31 (7) would classify the rest REPORT anyway; a family whose count
    is mostly REPORT is the instrument this repo keeps paying for.

    Keyed on the v2 ref prefix, so a v1 patch (whose strips are
    ``adjacent_ground`` exactly) reads nothing.

    A welded pair ACROSS a declared wall line (``declared_walls``, owner
    RULINGS 2026-10-15b) is the wall's own riser read again: forgiven up
    to its declared step (:class:`DeclaredWallSteps`), the excess reports."""
    out: List[Violation] = []
    for w in ways:
        if not str(w.ref or "").startswith(V2_ADJACENT_GROUND_REF_PREFIX):
            continue
        ring = w.nids
        for i in range(len(ring) - 1):
            nid_a, nid_b = ring[i], ring[i + 1]
            if nid_a not in nodes or nid_b not in nodes or nid_a == nid_b:
                continue
            ea = w.elevs[i] if i < len(w.elevs) else None
            eb = w.elevs[i + 1] if i + 1 < len(w.elevs) else None
            if ea is None or eb is None:
                continue
            de = abs(float(ea) - float(eb))
            if de <= min_step_m:
                continue
            xa, ya = ll_to_m(*nodes[nid_a])
            xb, yb = ll_to_m(*nodes[nid_b])
            dist = math.hypot(xb - xa, yb - ya)
            grade = de / dist if dist > 1e-9 else float("inf")
            if grade <= cliff_grade:
                continue
            if (declared_walls is not None
                    and de <= declared_walls.allowance(xa, ya, xb, yb)):
                continue                     # the declared wall's riser (15b)
            out.append(Violation(
                grade_pct=grade * 100,
                excess_pct=grade * 100,
                distance_m=dist,
                de_m=de,
                way_a=w, way_b=w,
                pt_a=(xa, ya), pt_b=(xb, yb),
                elev_a=float(ea), elev_b=float(eb)))
    out.sort(key=lambda v: -v.de_m)
    return out


# ── #97 M1 THE GROUNDSIDE CUT-BACK STRIP ─────────────────────────────
#: The family key of the stand-off strip between a groundside road and
#: the adjacent-ground zone (or airside face) cut back from it (issue #97
#: M1; ``zones.toml groundside_cutback_m``).  REPORT-ONLY: the law the
#: strip should hold is the owner's intent question Q-97 (#58).
GROUNDSIDE_CUTBACK_FAMILY = "groundside_cutback"
#: The ``out_of_scope`` stamp every ``groundside_cutback`` row carries:
#: the family is REPORT-ONLY — named and counted in its family, never
#: adjudicated — until Q-97 (#58) rules what the strip should hold.
GROUNDSIDE_CUTBACK_OUT_OF_SCOPE = "cutback_intent_q97"


def groundside_cutback_frame() -> Tuple[float, float]:
    """``(horizon_m, ramp_max)`` — the stand-off horizon is
    the ONE derivation ``constraints/groundside.groundside_ramps`` uses
    across the same stand-off (cut-back + weld spacing + snap margin), and
    the provisional reading line is that generator's own
    ``terrace.groundside_ramp_max`` — the only law any row prices a step
    across a groundside stand-off at.  Never typed here."""
    from auto_patch_v2.law import tables as _T
    law = _T.load_default()
    horizon = (law.tables.zones.adjacent_ground.groundside_cutback_m
               + law.tables.emit.identity.weld_spacing_m
               + _T.snap_margin_m(law))
    return horizon, _T.groundside_ramp_max(law)


def _lot_chords_outside(role: str, ring, holes) -> set:
    """``constraints/roads.lot_chords_outside`` under the default law (the
    identity spacing and snap margin it reads are the same in every
    ruleset); empty with no engine (the bare-patch CLI)."""
    try:
        from auto_patch_v2.constraints.roads import lot_chords_outside
        from auto_patch_v2.law import tables as _T
    except ImportError:                                 # pragma: no cover
        return set()
    return lot_chords_outside(role, list(ring), [list(h) for h in holes], _T.load_default())


def _check_groundside_cutback(ways: List[Way],
                              nodes: Dict[str, Tuple[float, float]],
                              ll_to_m, horizon_m: float,
                              ramp_max: float) -> List[Violation]:
    """THE CUT-BACK STRIP (issue #97 M1; scout road97, sw0929b_HECA).

    ``planar/zones.zone_regions`` cuts every adjacent-ground band back
    ``groundside_cutback_m`` (+ the snap margin) from groundside pavement,
    so a road and the zone beside it never share a vertex and "the gap
    terraces".  Nothing priced that terrace: ``groundside_ramps`` pairs
    APRON vertices only, ``adjacent_ground_step`` is within ONE zone face,
    and ``cross_shape`` reads a sub-metre strip as noise.  At HECA
    route19 the strip carried +0.81 m over 0.96 m for 165 m, unseen.

    The pair is a ROAD-family ring vertex and the NEAREST vertex of an
    ``adjacent_ground:*`` zone face or an aircraft-pavement face other
    than apron (apron is ``groundside_ramps``' own row) across the strip —
    within the stand-off horizon and not the same node (identity, not
    ``SHARED_VERTEX_TOL_M``: the strip is 0.48-0.95 m at HECA, so the
    census weld tolerance of 0.5 m would drop its narrow half).  A row is a pair
    whose terrace grade exceeds ``ramp_max``; ``de_m`` is the step,
    ``distance_m`` the strip width.  REPORT-ONLY (``solver =
    "diagnostic"``, ``cockpit = "grade"``): no solve row, because what the
    strip should carry is Q-97's intent."""
    import numpy as np
    from scipy.spatial import cKDTree
    far_xy: List[Tuple[float, float]] = []
    far_rec: List[Tuple[Way, float, str]] = []
    for w in ways:
        is_zone = str(w.ref or "").startswith(V2_ADJACENT_GROUND_REF_PREFIX)
        if not is_zone and (law_role(w) not in _ZONE_ON_PAVEMENT_ROLES
                            or law_role(w) == "apron"):
            continue
        for i, nid in enumerate(w.nids[:-1] if len(w.nids) > 1 else w.nids):
            e = w.elevs[i] if i < len(w.elevs) else None
            if e is None or nid not in nodes:
                continue
            far_xy.append(ll_to_m(*nodes[nid]))
            far_rec.append((w, float(e), nid))
    if not far_xy:
        return []
    tree = cKDTree(np.asarray(far_xy))
    out: List[Violation] = []
    seen: set = set()
    for w in ways:
        if law_role(w) not in _ROAD_FAMILY_ROLES:
            continue
        for i, nid in enumerate(w.nids[:-1] if len(w.nids) > 1 else w.nids):
            e = w.elevs[i] if i < len(w.elevs) else None
            if e is None or nid not in nodes:
                continue
            xa, ya = ll_to_m(*nodes[nid])
            d, j = tree.query((xa, ya))
            if not (0.0 < d <= horizon_m):
                continue
            wb, eb, nb = far_rec[int(j)]
            if nb == nid or (nid, nb) in seen:
                continue
            seen.add((nid, nb))
            de = abs(float(e) - eb)
            grade = de / d
            if grade <= ramp_max:
                continue
            xb, yb = far_xy[int(j)]
            v = Violation(
                grade_pct=grade * 100, excess_pct=(grade - ramp_max) * 100,
                distance_m=float(d), de_m=de, way_a=w, way_b=wb,
                pt_a=(xa, ya), pt_b=(xb, yb),
                elev_a=float(e), elev_b=eb)
            v.lat, v.lon = nodes[nid]
            v.out_of_scope = GROUNDSIDE_CUTBACK_OUT_OF_SCOPE
            out.append(v)
    out.sort(key=lambda v: -v.de_m)
    return out


# ── §41 (2) THE ZONE STANDING ON PAVEMENT ─────────────────────────
#: The family key of the adjacent-ground zone strip standing on aircraft
#: pavement (spec §41 (2); owner RULINGS 2026-09-13co item 2).
ZONE_ON_PAVEMENT_FAMILY = "zone_on_pavement"

#: The area of overlap above which a strip on pavement is CRITICAL and not
#: emit rounding (spec §41 (2)).
ZONE_ON_PAVEMENT_MIN_AREA_M2 = 0.5

#: The AIRCRAFT-pavement roles a zone strip may never stand on — the
#: emitter's own ``emit.terrace.shape_roles``.  NOTE (blast role-literal
#: hazard): renaming a role VALUE in the v2 role register silently empties
#: this set.  Roads, pads, buildings and groundside are NOT here: a zone
#: band's stand-off from those is a different law (``zones.toml
#: groundside_cutback_m``), already priced.
_ZONE_ON_PAVEMENT_ROLES = frozenset({
    "runway", "runway_crossing", "primary_parallel", "secondary_parallel",
    "stub", "cross_connector", "junction", "apron",
})


def _zone_on_pavement_area(strip, pavement) -> float:
    """The m² of ``strip`` standing on the SOLID of the ``pavement``
    polygons — the frame the law is stated in.

    THE FRAME IS THE SOLID, AND THAT IS THE WHOLE READING.  A pavement
    face's ring may enclose a large HOLE (HECA's ``primary_parallel:pav73``
    is a loop: a 202,427 m² ring around a 162,110 m² hole), and the ground
    inside that loop is LAWFUL adjacent ground.  Read ring-blind, HECA's
    1.0.329 patch reports 74 strips / 586,619 m² "on pavement"; read in the
    solid frame, which is what the ruling means, it reports 0.0 m².  A
    ring-frame census here would demand the deletion of every band inside
    a taxiway loop."""
    from shapely.ops import unary_union
    if strip is None or strip.is_empty or not pavement:
        return 0.0
    try:
        return float(strip.intersection(unary_union(list(pavement))).area)
    except Exception:                                     # pragma: no cover
        return 0.0


def _check_zone_on_pavement(ways: List[Way],
                            nodes: Dict[str, Tuple[float, float]],
                            ll_to_m,
                            face_holes_m: Optional[dict] = None,
                            min_area_m2: float = ZONE_ON_PAVEMENT_MIN_AREA_M2
                            ) -> List[Violation]:
    """§41 (2) — ZONES ARE CLIPPED OUT OF PAVEMENT (owner RULINGS
    2026-09-13co item 2; spec §41 (2)): an ``adjacent_ground:*`` strip
    standing on an aircraft-pavement face's solid is a defect the census
    names, CRITICAL over ``min_area_m2``.

    ONE ROW PER STRIP, its metric (``de_m``) the OVERLAP AREA in m² and no
    grade priced — the defect is that two authorities own one patch of
    ground, which breaks no pair law (``harness/census.py`` prices PAIRS OF
    VALUES: a face lying flat on another reports zero rows however wrong
    it is).  The face's HOLES come from the sidecar (``face_holes``), so
    the reading is the solid frame; see :func:`_zone_on_pavement_area`.

    Measured on the owner's 1.0.329 HECA patch: 0 rows — v2's
    ``planar/zones.py`` already subtracts every cell at the zone's own
    derivation site.  The family is the GUARD on that, and the instrument
    the ruling is stated in."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    pav = []
    for w in ways:
        if w.role not in _ZONE_ON_PAVEMENT_ROLES:
            continue
        pts = [ll_to_m(*nodes[n]) for n in w.nids if n in nodes]
        if len(pts) < 4:
            continue
        holes = (face_holes_m or {}).get(str(w.tags.get("shapeID"))) or []
        try:
            g = Polygon(pts, [h for h in holes if len(h) >= 4])
            if not g.is_valid:
                g = g.buffer(0)
        except Exception:                                 # pragma: no cover
            continue
        if not g.is_empty:
            pav.append(g)
    if not pav:
        return []
    out: List[Violation] = []
    for w in ways:
        if not str(w.ref or "").startswith(V2_ADJACENT_GROUND_REF_PREFIX):
            continue
        pts = [ll_to_m(*nodes[n]) for n in w.nids if n in nodes]
        if len(pts) < 4:
            continue
        # THE STRIP IS READ IN THE SOLID FRAME TOO (NLWF 2026-09-21, #18).
        # A zone-2 strip is a RING around the runway and its zone 1 —
        # the emitted way is its exterior, its hole is the runway's
        # outline and lives in the sidecar under the STRIP's own
        # shapeID.  Read ring-blind, the strip's "solid" is the disk and
        # the whole runway sits inside it: NLWF reported ONE row of
        # 34,069.6 m² (the runway is 33,600 m²) and an adjudicated FAIL
        # on an airport whose strips stand on 0.0 m² of pavement.  The
        # same sidecar key that gives the pavement its hole gives the
        # strip its own.
        holes = (face_holes_m or {}).get(str(w.tags.get("shapeID"))) or []
        try:
            s = Polygon(pts, [h for h in holes if len(h) >= 4])
            if not s.is_valid:
                s = s.buffer(0)
        except Exception:                                 # pragma: no cover
            continue
        area = _zone_on_pavement_area(s, pav)
        if area <= float(min_area_m2):
            continue
        try:
            c = s.intersection(unary_union(pav)).representative_point()
        except Exception:                                 # pragma: no cover
            c = s.representative_point()
        # the row's own site, in the row's own frame (RULINGS 2026-09-12aj (a))
        lat, lon = _rate_row_site(ll_to_m, (c.x, c.y), (c.x, c.y))
        v = Violation(
            grade_pct=0.0, excess_pct=0.0, distance_m=0.0,
            de_m=area, way_a=w, way_b=w,
            pt_a=(0.0, 0.0), pt_b=(0.0, 0.0), elev_a=0.0, elev_b=0.0)
        v.lat, v.lon = lat, lon
        out.append(v)
    out.sort(key=lambda v: -v.de_m)
    return out


# ── THE RUNWAY-EDGE TIE (RULINGS 2026-09-06p (1)/(3)) ─────────────
#: The key of the geometric runway-edge tie family — the SAME key the v2
#: verify reports under (``auto_patch_v2.verify.strips.FAMILY_STRIP_
#: TRANSVERSE``) so the two row sets diff by (family, roles, site).
RUNWAY_EDGE_TIE_FAMILY = "strip_transverse"
#: The ``ref`` prefix of a v2 graded-strip way (``planar/zones.py``:
#: ``adjacent_ground:<family>:<class>:zone<k>#<n>``).  The family below is
#: KEYED on it: a patch carrying no such way (a v1 patch) reads nothing.
V2_ADJACENT_GROUND_REF_PREFIX = "adjacent_ground:"
#: The wall crest role — exempt from the tie (06p (1)).
_TIE_WALL_ROLE = "retaining_wall"


def runway_edge_tie_frame(ways: List[Way], nodes: Dict[str, Tuple[float, float]],
                          ll_to_m, law) -> Tuple[list, list, Dict[str, tuple], Dict[str, Way]]:
    """The tie's READING FRAME of one parsed patch — ``(points, edges,
    axes, runway_way_by_ref)`` for ``auto_patch_v2.verify.strips.
    runway_edge_tie`` — shared by the oracle family below and
    ``tools/harness/runway_edge_tie.py`` (one derivation of the
    population, the edges and the abeam axes; the two cannot disagree).

    * ``edges``: every ring edge of every runway-family way (``runway`` /
      ``runway_crossing``), with the way's ``ref`` (the ``+`` suffix of a
      split half dropped) and its ``code_number`` / ``code_letter`` tags;
    * ``axes``: per runway ref the principal axis of its ``runway`` rings
      (``grade_law.runway_axis_and_width``) as ``(a, unit, L)`` — abeam
      is ``0 ≤ s ≤ L``;
    * ``points``: one per node of every OTHER way (the runway family's
      own and ``retaining_wall`` nodes excluded), the first way naming
      it; a node on graded-strip ways ONLY reads both ways.  The label is
      ``(role, way)``."""
    from auto_patch_v2.verify.strips import RUNWAY_FAMILY
    rw_way: Dict[str, Way] = {}
    edges: list = []
    pts_by_ref: Dict[str, list] = {}
    for w in ways:
        role = effective_role(w)
        if role not in RUNWAY_FAMILY:
            continue
        ref = (w.ref or w.wid).split("+")[0]
        rw_way.setdefault(ref, w)
        cn = w.tags.get("code_number")
        cl = w.tags.get("code_letter") or None
        cn = int(cn) if cn not in (None, "") else None
        ring = w.nids
        if len(ring) > 1 and ring[0] == ring[-1]:
            ring = ring[:-1]
        pts = []
        for k, nid in enumerate(ring):
            if nid not in nodes or k >= len(w.elevs) or w.elevs[k] is None:
                pts = []
                break
            x, y = ll_to_m(*nodes[nid])
            pts.append((x, y, float(w.elevs[k])))
        if len(pts) < 3:
            continue
        if role == "runway":
            pts_by_ref.setdefault(ref, []).extend((x, y) for x, y, _z in pts)
        n = len(pts)
        for i in range(n):
            edges.append((pts[i], pts[(i + 1) % n], ref, cn, cl))
    axes: Dict[str, tuple] = {}
    # THE RUNWAY'S OWN SLAB where the sidecar publishes it (issue #1494; the
    # generator's ``constraints.strips.runway_groups`` axis, §40 (1), and the
    # v2 verify's ``verify.strips.groups``) — never a fit to the runway-role
    # rings: KDIJ's rings run ~70 m past both slab ends, and the fit read
    # taxiway vertices BEYOND runway 4's end as abeam it (1.94 m rows the
    # generator and the verify both leave to the end-corridor law)
    slabs: Dict[str, tuple] = {}
    if _ACTIVE_RUNWAY_AXES:
        from auto_patch_v2.verify.strips import published_slabs
        slabs = published_slabs(_ACTIVE_RUNWAY_AXES, ll_to_m)
    if _runway_axis_and_width is not None:
        for ref, pts in pts_by_ref.items():
            ax = slabs.get(ref) or _runway_axis_and_width(pts)
            if ax is None:
                continue
            (ax0, ay0), (bx, by), _w = ax
            L = math.hypot(bx - ax0, by - ay0)
            if L >= 1.0:
                # the 4th slot: the runway's DECLARED width (the published
                # ``runway_axes`` half_m, the generator's own), else the fit —
                # the tie's zone is measured from the CENTRELINE (2026-10-15c (1))
                declared = {str(r[0]): 2.0 * float(r[5]) for r in (_ACTIVE_RUNWAY_AXES or ())
                            if len(r) >= 6}
                # the 5th: the runway's published instrument status (#811)
                axes[ref] = ((ax0, ay0), ((bx - ax0) / L, (by - ay0) / L), L,
                             declared.get(ref, float(_w)),
                             _published_status_of(_ACTIVE_RUNWAY_AXES, ref))
    first: Dict[str, Tuple[Way, int]] = {}
    roles_at: Dict[str, set] = {}
    for w in ways:
        role = effective_role(w)
        if role in RUNWAY_FAMILY or role == _TIE_WALL_ROLE:
            for nid in w.nids:
                roles_at.setdefault(nid, set()).add("__exempt__")
            continue
        for k, nid in enumerate(w.nids[:-1] if len(w.nids) > 1 and w.nids[0] == w.nids[-1]
                                else w.nids):
            roles_at.setdefault(nid, set()).add(role or "?")
            first.setdefault(nid, (w, k))
    points = []
    for nid, (w, k) in first.items():
        rs = roles_at.get(nid, set())
        if "__exempt__" in rs or nid not in nodes:
            continue
        if k >= len(w.elevs) or w.elevs[k] is None:
            continue
        x, y = ll_to_m(*nodes[nid])
        points.append((nid, x, y, float(w.elevs[k]), rs == {"graded_strip"},
                       (effective_role(w) or "?", w)))
    return points, edges, axes, rw_way


def runway_edge_tie_law():
    """The v2 law bound to the run's active ruleset (the oracle's frame)."""
    from auto_patch_v2.law import Law
    return Law.load(ruleset=str(_ACTIVE_RULESET or _DEFAULT_RULESET).lower())


def _check_runway_edge_tie(ways: List[Way],
                           nodes: Dict[str, Tuple[float, float]],
                           ll_to_m, natural_shore_ll=None,
                           road_cap_governs_ll=None,
                           declared_walls: "Optional[DeclaredWallSteps]" = None
                           ) -> List[Violation]:
    """THE RUNWAY-EDGE TIE, geometric (RULINGS 2026-09-06p (1)/(3); owner
    sim read 2026-09-06o: ridges on both sides of HECA 05C/23C that both
    instruments PASSED — each read only the pairs the generators had
    published, and no pair had been minted to the runway edge 7 m away).

    Every vertex of every way — ANY role but the runway family's own
    (``runway`` / ``runway_crossing``) and a ``retaining_wall`` crest —
    lying abeam a runway-family ring edge inside that runway's zone-2
    half width is read against the edge's foot (the elevation
    interpolated along the edge): a defect when it stands ABOVE the foot
    by more than ``strip_transverse_bound(d)`` (the strip corridor's own
    transverse cap accumulated over ``d``, ``auto_patch_v2.law.tables``)
    plus the coarse quantum; a vertex of graded-strip ways ONLY is read
    either way (its fall side is the zone floor, the 06b reading).  The
    frame is :func:`runway_edge_tie_frame`, the geometry and the bound
    ``auto_patch_v2.verify.strips.runway_edge_tie`` — ONE core for this
    oracle, the v2 verify and ``tools/harness/runway_edge_tie.py`` — so
    the three cannot disagree about where a runway edge is or what it
    allows.

    KEYED ON v2's REFS: the family runs only on a patch whose graded
    strips carry ``ref = adjacent_ground:...`` (``V2_ADJACENT_GROUND_REF_
    PREFIX``).  The older ``adjacent_ground_tear`` family above matches
    ``w.ref == "adjacent_ground"`` exactly — the v1 emitter's spelling —
    and so NEVER matches a v2 strip: on every v2 patch that family is
    EMPTY by construction (measured 2026-09-06p), which is why the tie
    is a family of its own here rather than a case of it.  The runway
    code comes from the runway way's own ``code_number`` /
    ``code_letter`` tags (v2's ``face_tags``); the ruleset is the run's
    active one."""
    if not any((w.ref or "").startswith(V2_ADJACENT_GROUND_REF_PREFIX) for w in ways):
        return []
    from auto_patch_v2.verify.strips import (natural_shore_geometry,
                                             road_cap_geometry, runway_edge_tie)
    law = runway_edge_tie_law()
    q = law.tables.emit.instrument.coarse_noise_m
    edge_tol = law.tables.emit.identity.min_distinct_spacing_m
    points, edges, axes, rw_way = runway_edge_tie_frame(ways, nodes, ll_to_m, law)
    if not edges:
        return []
    out: List[Violation] = []
    # §37 (11) (7): the natural-shore wedges the build published — the
    # SAME reading ``verify/strips.strip_transverse`` takes (one core)
    shore = natural_shore_geometry(natural_shore_ll, ll_to_m, law)
    # OWNER RULINGS 2026-10-02ag (2): the published withdrawal, one core
    road_cap = road_cap_geometry(road_cap_governs_ll, ll_to_m, law)
    # owner RULINGS 2026-10-15b: a chord across a declared wall line (a
    # walled mouth at an edge bridge's back, 27r) reads its excess
    for h in runway_edge_tie(points, edges, axes, law, q, edge_tol,
                             natural_shore=shore, road_cap=road_cap,
                             declared_walls=declared_walls):
        _role, w = h.label
        out.append(Violation(
            grade_pct=100.0 * h.dz / h.d,
            excess_pct=100.0 * (abs(h.dz) - h.bound) / h.d,
            distance_m=h.d,
            de_m=abs(h.dz),
            way_a=w, way_b=rw_way.get(h.ref, w),
            pt_a=(h.x, h.y), pt_b=h.foot,
            elev_a=h.z, elev_b=h.z_foot,
            cap_pct=100.0 * h.bound / h.d))
    out.sort(key=lambda v: -v.de_m)
    return out


# ── Cross-shape graded-strip SEAM tear thresholds ───────────────
# MOVED (spec seam-continuity-v2 §1) to ``src/auto_patch/
# strip_seam_law.py`` — the constants, the graded-domain index, the
# open-ground predicate and the wall-straddle predicate now have ONE
# home that ``src/`` can read, so a generation-binding strip-seam law
# and this validator are lockstep by construction instead of by
# comment.  Imported at the top of this file; nothing here is a
# second copy.


# ── RUNWAY-STRIP WALL LAW (owner ruling 2026-08-01) ─────────────
# "Retaining walls are NEVER lawful at a runway edge — runway
# surroundings must grade away smoothly" (docs/RULINGS.md, runway-edge
# terrain law).  The emitter half is
# ``adjacent_ground.runway_strip_wall_keepout``; BOTH halves build the
# footprint from ``grade_law.runway_strip_wall_keepout_rings`` over the
# same emitted runway rings grouped by ``ref`` — lockstep by
# construction.  A wall vertex this far INSIDE a strip footprint is a
# violation; the margin absorbs the emitted-coordinate quantum so a face
# the emitter clipped AT the strip boundary does not flag on its own
# boundary vertices.
_WALL_STRIP_MARGIN_M = 0.05


def _point_in_rect_ring(px: float, py: float,
                        ring: List[Tuple[float, float]],
                        margin: float) -> bool:
    """Is ``(px, py)`` at least ``margin`` inside the PARALLELOGRAM closed
    ring ``ring`` (5 points, last repeating the first)?

    ``runway_strip_wall_keepout_rings`` emits rectangles, so the inset is
    exact in metres along both edge directions — which a centroid-scaling
    inset is not (a 3 km × 150 m strip would lose 50× more width than
    length).  Any other ring shape falls back to the even-odd test with no
    inset (honest: the law emits no such ring today)."""
    if len(ring) != 5:
        return _point_in_ring(px, py, ring[:-1])
    ox, oy = ring[0]
    e1x, e1y = ring[1][0] - ox, ring[1][1] - oy
    e2x, e2y = ring[3][0] - ox, ring[3][1] - oy
    l1 = math.hypot(e1x, e1y)
    l2 = math.hypot(e2x, e2y)
    if l1 <= 2.0 * margin or l2 <= 2.0 * margin:
        return False
    t1 = ((px - ox) * e1x + (py - oy) * e1y) / l1
    t2 = ((px - ox) * e2x + (py - oy) * e2y) / l2
    return (margin <= t1 <= l1 - margin) and (margin <= t2 <= l2 - margin)


#: STRIP STATION MEMBERSHIP EPSILON (issue #116).  How far OUTSIDE a
#: runway-strip footprint ring an emitted vertex may sit and still be read
#: as a station of that strip.  Set to the census's one identity tolerance
#: (``SHARED_VERTEX_TOL_M``, the solver's weld tolerance): a vertex within
#: the identity tolerance of the boundary IS on the boundary as far as this
#: instrument can tell, so it is ADMITTED rather than coin-flipped.
STRIP_STATION_BOUNDARY_EPS_M = SHARED_VERTEX_TOL_M


def _strip_station_inside(px: float, py: float,
                          ring: List[Tuple[float, float]]) -> bool:
    """IS ``(px, py)`` A STATION OF THE STRIP whose footprint is ``ring``?

    THE DEFECT THIS CLOSES (issue #116, lane terrace11c / #11).  The strip
    band's own rim vertices lie EXACTLY on this ring's boundary by
    construction — emitter and validator build the footprint from the same
    ``runway_strip_wall_keepout_rings`` call on the same numbers, which is
    the documented lockstep — so a margin-0 membership test decides every
    one of them on the last bit of the arithmetic.  And the footprint
    USED TO MOVE with the runway's vertex MULTISET: ``grade_law.
    runway_axis_and_width`` was a vertex-count-weighted PCA, so inserting
    a vertex anywhere on the runway ring shifted the centroid and tilted
    the axis.  Measured between two replay arms whose way -10100 and every
    vertex within 30 m of 30.0996269, 31.3974530 were BYTE-IDENTICAL: the
    reader visited 602 vs 603 strip stations and the census read a NEW
    ``strip_arc`` CRITICAL motion row (0.36 m over 37.27 m,
    ``runway|junction``) in ONE arm — 2.9 km from the only nodes that
    differed (A-only 9, B-only 13).  Synthetic twin
    (``tests/test_strip_station_invariance.py``): ONE extra runway vertex
    2.4 km away moved 318 stations to 217 and dropped the row.

    So the boundary is EPSILON-INCLUSIVE: the decision line is moved off
    the place where emitted vertices actually sit to a place where, by the
    same construction, none of them is.  Inclusive, not exclusive: an
    instrument may read a station twice, never go blind.

    THE OTHER HALF HAS SINCE LANDED (issue #190, owner ruling
    ``RULINGS 2026-10-02v`` (7)): the footprint's own derivation is now
    INSERTION-INVARIANT — ``runway_axis_and_width`` is the long side of
    the minimum-area rotated rectangle of the ring cloud's CONVEX HULL, so
    a vertex inserted on an edge moves the rectangle by nothing.  The
    epsilon STAYS, because the thing it answers is the other coupling: a
    rim vertex the emitter put exactly ON the boundary still has to read
    as inside, and that is a property of the emitter's own construction,
    not of the axis fit.  It is no longer load-bearing.

    THE one predicate every strip-footprint station set is built from, so
    the ``strip_arc``, ``strip_abeam``, ``resa_transverse`` and ``raoa``
    readers can never disagree about where a strip is.
    """
    return _point_in_rect_ring(px, py, ring, -STRIP_STATION_BOUNDARY_EPS_M)


def _strip_chain_start(pts, inside) -> int:
    """THE CANONICAL FIRST VERTEX of a closed strip ring's station chain —
    a function of the ring's own GEOMETRY, never of the emitted vertex
    order (issue #116, the "flips with the patch's start vertex" half).

    ``runway_strip_longitudinal_runs`` walks an OPEN chain, so on a closed
    ring the array boundary is an extra break: rotating the emitted start
    vertex moves that break and changes the station count (measured on the
    synthetic twin: 318 stations at rotation 0, 316 at rotation 37, local
    surface byte-identical).  Anchoring the start to the ring's own
    geometry makes the station set start-invariant by construction.

    Preferred start: the vertex FOLLOWING an outside-the-footprint vertex —
    that pair is already a break, so the array boundary costs no station —
    and among those the geometrically smallest, which is order-free.  With
    every vertex inside, the geometrically smallest vertex.  (A ring
    carrying STACKED nodes could still tie; stacked nodes are their own law
    family and outlawed.)"""
    n = len(pts)
    outs = [(i + 1) % n for i, f in enumerate(inside) if not f]
    cands = outs or range(n)
    return min(cands, key=lambda i: pts[i])


def _strip_station_runs(pts, axis, inside, closed: bool):
    """``runway_strip_longitudinal_runs`` on an ORDER-INVARIANT chain.

    Same runs, same law (the shared emitter/validator split), but a closed
    ring is rotated to its canonical start (``_strip_chain_start``) first
    and the returned index lists are mapped back to the caller's own
    indices.  THE one place a strip station chain is built."""
    if _runway_strip_longitudinal_runs is None:        # pragma: no cover
        return []
    n = len(pts)
    if not closed or n < 2 or not any(inside):
        return _runway_strip_longitudinal_runs(pts, axis, inside)
    k = _strip_chain_start(pts, inside)
    if k == 0:
        return _runway_strip_longitudinal_runs(pts, axis, inside)
    order = [(i + k) % n for i in range(n)]
    runs = _runway_strip_longitudinal_runs(
        [pts[i] for i in order], axis, [inside[i] for i in order])
    return [[order[i] for i in run] for run in runs]


# ── THE ACTIVE RULESET (phase B) ─────────────────────────────────────
# The census judges in the ruleset the BUILD ran under — carried by the
# ``.axes.json`` sidecar's ``ruleset`` key and never re-resolved from the
# ICAO identifier here.  That is the two-instruments law applied to
# authority: production emits what it did, and the validator judges the
# same law.  A sidecar predating the split has no key; the module default
# then applies and ``run_checks`` says so out loud.
_ACTIVE_RULESET = _DEFAULT_RULESET


def _set_active_ruleset(key) -> str:
    """Install the sidecar's ruleset for this run and return it."""
    global _ACTIVE_RULESET
    _ACTIVE_RULESET = str(key or _DEFAULT_RULESET)
    return _ACTIVE_RULESET


def _runway_strip_groups(ways: List[Way], nodes, ll_to_m, with_ref: bool = False):
    """One record per RUNWAY of this patch:
    ``(rings, axis_unit, code_number, length_m, code_letter)`` — the strip
    FOOTPRINT rings in the check's metre frame plus the runway's
    along-axis unit vector, aerodrome code number and (phase B) the code
    LETTER the FAA-keyed tables need.

    ``[]`` when the law module is unavailable or the patch carries no
    runway.  Runway ways are grouped by ``ref`` first: a tile cut or a
    runway crossing leaves one runway as several ways, and a fragment's own
    principal axis is not the runway's.

    THE one place the check derives strip geometry; both the wall law's
    footprint (``_runway_strip_keepout_rings``) and the abeam-longitudinal
    reader read it, so they cannot disagree about where a strip is."""
    if _runway_axis_and_width is None:
        return []
    groups: Dict[str, List[Tuple[float, float]]] = {}
    for w in ways:
        if w.role != "runway":
            continue
        # FRAME CONGRUENCE (rsa-law amendment 4, landed with the terrace
        # flip-readiness round §1).  ``w.nids`` is a CLOSED ring — the
        # first vertex repeats at the end — and feeding the duplicate
        # into the principal-axis fit weights that corner twice.  The
        # emitter derives the same footprint from ``_open_coords``, so
        # the two frames disagreed: endpoints shifted 0.27-0.98 m and
        # ring width by up to 1.19 m, which is exactly the drift class
        # that lets a wall or joint sit inside one footprint and outside
        # the other.  Dedupe the closing vertex (the transverse
        # checker's own ``nids[:-1]`` pattern) so emitter and validator
        # read ONE strip.
        nids = w.nids
        if len(nids) > 1 and nids[0] == nids[-1]:
            nids = nids[:-1]
        pts = [ll_to_m(*nodes[n]) for n in nids if n in nodes]
        if len(pts) < 3:
            continue
        groups.setdefault(w.ref or w.wid, []).extend(pts)
    # THE RUNWAY'S OWN SLAB where the sidecar publishes it (``runway_axes``,
    # ``verify.strips.published_slabs``) — the generator's strip footprint
    # (``constraints.strips.runway_groups``, §40 (1)), never a fit to the
    # runway-role rings.  Measured CYXY (lane rwyzone15c phase 5): 14L/32R's
    # rings fit 90.2 m wide and 29.5 m off its centreline (on main as on
    # the branch), so this footprint read strip stations the generator's
    # rect never holds (a ``strip_arc`` row at 60.717927, -135.071538 on a
    # taxi-C lip vertex 85 m off the centreline).  The fit stays the fallback
    # for a patch without the key.
    slabs: Dict[str, tuple] = {}
    if _ACTIVE_RUNWAY_AXES:
        from auto_patch_v2.verify.strips import published_slabs
        slabs = published_slabs(_ACTIVE_RUNWAY_AXES, ll_to_m)
    out = []
    for ref, pts in groups.items():
        grp = _strip_group_of_axis(slabs.get(ref) or _runway_axis_and_width(pts), ll_to_m)
        if grp is not None:
            out.append((ref, grp) if with_ref else grp)
    return out


#: The sidecar's ``runway_axes`` rows of this run (the slabs and their
#: overruns, ``verify.strips.published_slabs``): the RSA length is measured
#: from the runway END (owner RULINGS 2026-10-15c (2)), and only these rows
#: say how far a slab end stands past it.  Installed by ``run_checks``.
_ACTIVE_RUNWAY_AXES: Optional[list] = None

#: RULINGS 2026-10-26n: runway ref -> the grade-change rate per metre a
#: steep runway's junction curves yielded to (sidecar
#: ``runway_caps[].curve_rate_per_m``, the build's own record) — the rate
#: its ring and the strip along it are read at, where that is the looser
_ACTIVE_RUNWAY_CURVE_RATE: Dict[str, float] = {}


def _runway_curve_rates(runway_caps: Optional[list]) -> Dict[str, float]:
    """``{ref: rate}`` off the published ``runway_caps`` records."""
    return {str(r["ref"]): float(r["curve_rate_per_m"]) for r in (runway_caps or ())
            if isinstance(r, dict) and r.get("ref")
            and r.get("curve_rate_per_m") is not None}


def _curve_rate_of(ref: Optional[str]) -> float:
    """The yielded curve rate of runway ``ref`` (a crossing's ``A+B``: the
    loosest), or 0.0."""
    if not ref or not _ACTIVE_RUNWAY_CURVE_RATE:
        return 0.0
    return max((_ACTIVE_RUNWAY_CURVE_RATE.get(r, 0.0) for r in str(ref).split("+")),
               default=0.0)
#: RULINGS 2026-10-30d: runway ref -> the longitudinal cap a runway's own
#: pins YIELDED it to (sidecar ``runway_caps[]`` with ``yielded``) — the
#: cap the graded strip along it is read at, where that is the looser.
_ACTIVE_RUNWAY_YIELD_CAP: Dict[str, float] = {}


def _runway_yield_caps(runway_caps: Optional[list]) -> Dict[str, float]:
    """``{ref: cap}`` off the published ``runway_caps`` records that yielded."""
    return {str(r["ref"]): float(r["cap"]) for r in (runway_caps or ())
            if isinstance(r, dict) and r.get("ref") and r.get("yielded")
            and r.get("cap") is not None}


def _yield_cap_of(ref: Optional[str]) -> Optional[float]:
    """The yielded longitudinal cap of runway ``ref`` (a crossing's
    ``A+B``: the loosest), or ``None``."""
    if not ref or not _ACTIVE_RUNWAY_YIELD_CAP:
        return None
    vals = [_ACTIVE_RUNWAY_YIELD_CAP[r] for r in str(ref).split("+")
            if r in _ACTIVE_RUNWAY_YIELD_CAP]
    return max(vals) if vals else None
_MIN_END_LEN_M = 0.01


def _matched_axis_row(axis, ll_to_m=None):
    """The sidecar ``runway_axes`` row whose two ends lie nearest the
    fitted ``axis`` ends (either orientation), within the 1 km a slab end
    can stand from its runway-ring end; ``None`` without one."""
    if not _ACTIVE_RUNWAY_AXES or ll_to_m is None or axis is None:
        return None
    (ax, ay), (bx, by), _w = axis
    best = None
    for r in _ACTIVE_RUNWAY_AXES:
        if len(r) < 5:
            continue
        pa = ll_to_m(float(r[1]), float(r[2]))
        pb = ll_to_m(float(r[3]), float(r[4]))
        d = min(math.hypot(pa[0] - ax, pa[1] - ay) + math.hypot(pb[0] - bx, pb[1] - by),
                math.hypot(pb[0] - ax, pb[1] - ay) + math.hypot(pa[0] - bx, pa[1] - by))
        if d < 1000.0 and (best is None or d < best[0]):
            best = (d, r)
    return best[1] if best else None


def _published_code_and_letter(row, length_m, width_m):
    """``(code_number, code_letter)`` of a runway: the sidecar row's slots
    11 / 12 (``auto_patch_v2.verify.runway_witness``, the reader verify
    shares), else the shared classifier on the fitted length and width."""
    try:
        from auto_patch_v2.law.reference_code import (runway_code_letter,
                                                      runway_code_number)
        from auto_patch_v2.verify.runway_witness import (published_code_letter,
                                                         published_code_number)
        law, _p = _runway_end_profile_law()
    except Exception:                                   # pragma: no cover
        return 4, None
    rows = [row] if row is not None else []
    ref = row[0] if row is not None else None
    return (published_code_number(rows, ref, length_m, law),
            published_code_letter(rows, ref, runway_code_letter(law, width_m)))


def _published_end_classes(a_end, b_end, ll_to_m=None):
    """``(class at a_end, class at b_end)``: the approach classes the
    sidecar publishes for the runway whose ends these are (``runway_axes``
    slots 13 / 14, read by ``auto_patch_v2.verify.runway_witness`` — the
    reader verify shares); ``None`` where no row carries them (a patch
    predating the slots)."""
    row = _matched_axis_row((a_end, b_end, 0.0), ll_to_m)
    if row is None:
        return None
    from auto_patch_v2.verify.runway_witness import published_end_classes
    return published_end_classes([row], row[0], a_end, b_end, ll_to_m)


def _published_status_of(rows, ref) -> int:
    """The runway's published instrument status (#811;
    ``auto_patch_v2.verify.runway_witness.published_status``), 0 without
    the engine or the row."""
    try:
        from auto_patch_v2.verify.runway_witness import published_status
    except Exception:                                   # pragma: no cover
        return 0
    return published_status(rows, ref)


def _rsa_end_lengths(axis, code, letter, ll_to_m=None, status=0):
    """``(beyond axis a, beyond axis b)`` — the generator's RSA length
    (``auto_patch_v2.law.tables.runway_safety_area_length_m``) less each
    end's published overrun, the end matched to the slab end nearer it
    (``constraints.strips.runway_groups``' own rule).  ``None`` without the
    v2 law (the v1 table then stands)."""
    try:
        from auto_patch_v2.law.tables import runway_safety_area_length_m
        law, _p = _runway_end_profile_law()
    except Exception:                                   # pragma: no cover
        return None
    rsa = runway_safety_area_length_m(law, code, letter, status)
    oa = ob = 0.0
    if _ACTIVE_RUNWAY_AXES and ll_to_m is not None:
        (ax, ay), (bx, by), _w = axis
        best = None
        for r in _ACTIVE_RUNWAY_AXES:
            if len(r) < 8:
                continue
            pa = ll_to_m(float(r[1]), float(r[2]))
            pb = ll_to_m(float(r[3]), float(r[4]))
            same = math.hypot(pa[0] - ax, pa[1] - ay) + math.hypot(pb[0] - bx, pb[1] - by)
            flip = math.hypot(pb[0] - ax, pb[1] - ay) + math.hypot(pa[0] - bx, pa[1] - by)
            # the END AREA's own length where published (RULINGS 2026-10-15g (C))
            la, lb = (float(r[8]), float(r[9])) if len(r) >= 10 else (rsa, rsa)
            cand = (min(same, flip), float(r[6]), float(r[7]), la, lb) if same <= flip else \
                (flip, float(r[7]), float(r[6]), lb, la)
            if best is None or cand[0] < best[0]:
                best = cand
        # a slab end lies ~one overrun from the runway-ring end: a match is
        # within a few hundred metres, never another runway's
        if best is not None and best[0] < 1000.0:
            oa, ob = best[1], best[2]
            return (max(_MIN_END_LEN_M, best[3] - oa), max(_MIN_END_LEN_M, best[4] - ob))
    # an overrun as long as the RSA leaves no corridor beyond the slab: a
    # 1 cm ring (the readers' rectangle tests divide by its sides)
    return (max(_MIN_END_LEN_M, rsa - oa), max(_MIN_END_LEN_M, rsa - ob))


def _strip_group_of_axis(axis, ll_to_m=None):
    """``(rings, axis_unit, code_number, length_m, code_letter)`` for one
    runway axis ``((ax, ay), (bx, by), width_m)`` — the strip footprint a
    ``_runway_strip_groups`` record carries, or ``None`` for no axis.
    ``rings[0]`` is the LATERAL graded-strip rectangle (between the ends)
    and ``rings[1:]`` the two END corridors — the split the
    abeam-longitudinal law needs (see ``grade_law.
    runway_strip_lateral_footprint_ring``)."""
    if axis is None:
        return None
    (ax, ay), (bx, by), width_m = axis
    length = math.hypot(bx - ax, by - ay)
    if length < 1.0:
        return None
    # THE LOADER'S STAMP (regulation-conformance spec §3.1/§3.2): the code
    # and letter the build published for the runway this axis is, never a
    # census classifier; a patch predating the slots reads the ONE shared
    # classifier (``auto_patch_v2.law.reference_code``) on the fitted axis
    row = _matched_axis_row(axis, ll_to_m)
    code, letter = _published_code_and_letter(row, length, width_m)
    # the runway's instrument status as published (#811): the strip's
    # half-width and the RSA are read by it
    status = _published_status_of([row], row[0]) if row else 0
    rings = _runway_strip_wall_keepout_rings(
        (ax, ay), (bx, by), width_m, letter, _ACTIVE_RULESET,
        end_len_m=_rsa_end_lengths(axis, code, letter, ll_to_m, status),
        status=status)
    return (rings, ((bx - ax) / length, (by - ay) / length), code, length, letter)


def _runway_strip_keepout_rings(ways: List[Way], nodes, ll_to_m):
    """The runway STRIP footprints of this patch, as closed rings (the
    wall law's consumer view of ``_runway_strip_groups``)."""
    rings = []
    for group_rings, _axis, _code, _length, _lett in _runway_strip_groups(
            ways, nodes, ll_to_m):
        rings.extend(group_rings)
    return rings


#: the RUNWAY strips a pack portal's cut may stand in (RULINGS 2026-10-26k);
#: a taxiway's strip still refuses it
_PORTAL_STRIP_ROLES = frozenset({"runway", "runway_crossing"})


def _portal_cut_regions(portal_cuts_ll, ll_to_m):
    """The rim polygons, in metres, of the cuts a pack portal pins
    (``pipeline/publication.portal_cuts``; owner RULINGS 2026-10-26k: they
    may stand inside the RUNWAY strip keep-out) — the shape of
    :func:`_object_cut_regions`, one witness for both strip families."""
    from shapely.geometry import Polygon
    out = []
    for rec in (portal_cuts_ll or []):
        ring = [ll_to_m(float(la), float(lo)) for la, lo in (rec.get("outline_ll") or [])]
        if len(ring) < 3:
            continue
        g = Polygon(ring)
        g = g if g.is_valid else g.buffer(0)
        if not g.is_empty:
            out.append(g)
    return out


def _check_no_wall_in_runway_strip(ways: List[Way], nodes, ll_to_m,
                                   portal_cuts_ll: Optional[list] = None
                                   ) -> List[Violation]:
    """Every ``retaining_wall`` vertex standing inside a runway strip
    footprint (owner ruling 2026-08-01).  Cap ZERO — a wall there is
    inadmissible geometry, not an over-cap grade, so the reported
    ``grade_pct`` carries the vertex's depth INSIDE the footprint (metres)
    rather than a slope."""
    rings = _runway_strip_keepout_rings(ways, nodes, ll_to_m)
    if not rings:
        return []
    from shapely.geometry import Point
    portal = _portal_cut_regions(portal_cuts_ll, ll_to_m)
    out: List[Violation] = []
    for w in ways:
        if w.role != "retaining_wall":
            continue
        for k, nid in enumerate(w.nids):
            if nid not in nodes:
                continue
            x, y = ll_to_m(*nodes[nid])
            if not any(_point_in_rect_ring(x, y, r, _WALL_STRIP_MARGIN_M)
                       for r in rings):
                continue
            if any(g.distance(Point(x, y)) <= SHARED_VERTEX_TOL_M for g in portal):
                continue     # RULINGS 2026-10-26k: a pack portal's own cut
            z = w.elevs[k] if k < len(w.elevs) else None
            z = 0.0 if z is None else float(z)
            out.append(Violation(
                grade_pct=0.0, excess_pct=0.0, distance_m=0.0, de_m=0.0,
                way_a=w, way_b=w, pt_a=(x, y), pt_b=(x, y),
                elev_a=z, elev_b=z))
            break        # one violation per WAY (the face is the defect)
    return out


# ── ABEAM-LONGITUDINAL STRIP LAW (§2, standards gap G-2) ────────
# The VALIDATOR TWIN of ``grade_law.runway_strip_longitudinal_clamp``.
# ICAO Annex 14 §3.4.13 caps the graded strip's ALONG-RUNWAY slope by code
# number (1.5 % code 4 / 1.75 % code 3 / 2 % code 1-2); FAA AC 150/5300-13B
# §3.16.5 item 1 says the same ground carries the RUNWAY's own longitudinal
# standard between the ends.  Nothing in this repo read that axis before —
# the lateral corridor law bounds a band vertex against the pavement edge at
# its own depth and never couples two stations along the runway — so this
# reader's rows are NEW VISIBILITY, and the honest expectation is that the
# count RISES when it is switched on: it sees ground that was never read.
#
# Lockstep is structural: the emitter and this reader call the SAME
# ``runway_strip_longitudinal_runs`` over the SAME footprint geometry, so
# they agree pair-for-pair about which pairs the longitudinal law binds.
#
# The band emitter rounds every band vertex to 0.1 m, so a PAIR carries a
# full decimetre of quantization; that is the allowance granted (the same
# constant the sloped-quad / weld-hub classes take).
_STRIP_LONGITUDINAL_ROLE = "graded_strip"

# The PAVEMENT roles whose nodes a band welds to (the weld-row skip above).
# NOTE (blast role-literal hazard): renaming a role VALUE in
# auto_patch/layout.py silently empties this set.
_STRIP_PAVEMENT_ROLES = frozenset({
    "runway", "runway_crossing", "primary_parallel", "secondary_parallel",
    "stub", "cross_connector", "junction", "apron", "terminal", "building",
    "service_road", "service_junction", "groundside_pavement",
    "tunnel_ramp", "hangar_pad",
})
# Pairs shorter than this along-axis carry more rounding than signal (a
# 0.1 m quantum over 0.2 m of run is 50 % of phantom grade); the allowance
# alone does not separate them, so they are not censused.  One station step
# is the emitter's own along-frontage granularity.
_STRIP_LONGITUDINAL_MIN_RUN_M = 1.0


def _pavement_edge_junction_nids(ways):
    """``(owned, predicate)``: the node ids of every non-runway pavement
    way (``auto_patch_v2.constraints.end_lip.nonrunway_pavement_roles``)
    and THE pavement-edge-junction predicate the generators and verify
    use (``end_lip.pavement_edge_junction``; #763 phase 8) — a strip pair
    or station set touching one is the pavement edge's, not the strip's."""
    from auto_patch_v2.constraints.end_lip import (nonrunway_pavement_roles,
                                                   pavement_edge_junction)
    roles = nonrunway_pavement_roles(_runway_end_profile_law()[0])
    owned = {n for w in ways if w.role in roles for n in w.nids}
    return owned, pavement_edge_junction


def _check_strip_longitudinal_grade(ways: List[Way], nodes, ll_to_m,
                                    natural_shore_ll: Optional[list] = None
                                    ) -> Tuple[List[Violation], int, int]:
    """``(violations, n_pairs, n_ways)`` — every strip-band pair whose
    ALONG-RUNWAY slope exceeds the strip's by-code longitudinal cap.

    Only vertices INSIDE a runway strip footprint are read (that is where
    the law applies), and only pairs whose separation is predominantly
    along-axis: a transverse step is the graded strip's own mandatory
    cross-fall (Annex 14 §3.4.15), whose law is the lateral corridor's, and
    reading it here would demand that the drainage fall be flat.

    A pair whose BOTH endpoints are pavement nodes is skipped: that edge is
    the band's weld row, i.e. the pavement's own edge, and its longitudinal
    profile is the RUNWAY's law (``RUNWAY_MAX_GRADE`` + the vertical-curve
    rules), already read by the runway checks.  Skipping it here keeps this
    reader's population "strip GROUND", which is what G-2 is about."""
    if _runway_strip_longitudinal_runs is None or not _STRIP_PRECEDENCE:
        return [], 0, 0
    groups = _runway_strip_groups(ways, nodes, ll_to_m, with_ref=True)
    if not groups:
        return [], 0, 0
    pavement_nids: set = set()
    for w in ways:
        if w.role in _STRIP_PAVEMENT_ROLES:
            pavement_nids.update(w.nids)
    owned, junction = _pavement_edge_junction_nids(ways)
    bank = _natural_bank(natural_shore_ll, ll_to_m)
    out: List[Violation] = []
    n_pairs = 0
    hit_ways: set = set()
    seen_sites: set = set()     # one row per physical site (see _site_key)
    for w in ways:
        if w.role != _STRIP_LONGITUDINAL_ROLE:
            continue
        closed = len(w.nids) > 1 and w.nids[0] == w.nids[-1]
        nn = w.nids[:-1] if closed else w.nids
        pts: List[Tuple[float, float]] = []
        zs: List[Optional[float]] = []
        for k, nid in enumerate(nn):
            if nid not in nodes:
                pts, zs = [], []
                break
            x, y = ll_to_m(*nodes[nid])
            pts.append((x, y))
            zs.append(w.elevs[k] if k < len(w.elevs) else None)
        if len(pts) < 2:
            continue
        allow = _pair_quant_noise_m(w)
        if allow < SLOPED_QUAD_ROUNDING_NOISE_M:
            allow = SLOPED_QUAD_ROUNDING_NOISE_M
        for ref, (rings, axis, code, _length, letter) in groups:
            # BETWEEN THE ENDS only: ``rings[0]`` is the lateral graded
            # strip; the end corridors carry the runway-END regime's own
            # longitudinal law (FAA §3.16.5 items 2-4), read elsewhere.
            inside = [_strip_station_inside(px, py, rings[0])
                      for px, py in pts]
            if not any(inside):
                continue
            # RULINGS 2026-10-30d: the strip along a yielded runway
            # yields with it
            cap, arc_rate = _strip_longitudinal_law(
                code, letter, _ACTIVE_RULESET, yield_cap=_yield_cap_of(ref))
            for run in _strip_station_runs(pts, axis, inside,
                                           closed):
                for a, b in zip(run, run[1:]):
                    if zs[a] is None or zs[b] is None:
                        continue
                    if nn[a] in pavement_nids and nn[b] in pavement_nids:
                        continue
                    if junction((nn[a], nn[b]), owned):
                        continue      # a pavement-edge junction (end_lip, #763 phase 8)
                    if _in_bank(bank, pts[a], pts[b]):
                        continue      # the natural-shore bank yields (Q52)
                    ds = abs((pts[b][0] - pts[a][0]) * axis[0]
                             + (pts[b][1] - pts[a][1]) * axis[1])
                    if ds < _STRIP_LONGITUDINAL_MIN_RUN_M:
                        continue
                    _site = _site_key(pts[a], pts[b])
                    if _site in seen_sites:
                        continue    # same physical pair, another band
                    seen_sites.add(_site)
                    n_pairs += 1
                    dz = abs(float(zs[b]) - float(zs[a]))
                    if dz <= cap * ds + allow:
                        continue
                    hit_ways.add(w.wid)
                    out.append(Violation(
                        grade_pct=100.0 * dz / ds,
                        excess_pct=100.0 * (dz - cap * ds - allow) / ds,
                        distance_m=ds, de_m=dz,
                        way_a=w, way_b=w,
                        pt_a=pts[a], pt_b=pts[b],
                        elev_a=float(zs[a]), elev_b=float(zs[b])))
    out.sort(key=lambda v: -v.grade_pct)
    return out, n_pairs, len(hit_ways)


# ══════════════════════════════════════════════════════════════════════
# VALIDATOR TWINS FOR THE REMAINING REG FAMILIES
# (spec docs/specs/DRAFT-reg-families-round-spec.md rounds A and B)
#
# Each reader below evaluates THE SAME ``grade_law`` function its
# generation-binding half evaluates, in the ruleset the SIDECAR records —
# so the surface we build and the surface we check cannot drift, and a
# family cannot be lawful under one authority and judged under another.
# ══════════════════════════════════════════════════════════════════════

#: A rate instrument reading an emit quantum at a station spacing has a
#: BLIND SPOT — a grade-change reading it cannot distinguish from pure
#: rounding.  A row inside it is PASS-with-residual (materiality law),
#: never iterated on.  Documented exactly as the RSA lane documented the
#: slope reader's.
#:
#: BROKEN-INSTRUMENT FIX (2026-08-05, verdict (d)): the old constant was
#: ``0.1 / 30.0`` — the quantum divided by an ASSUMED 30 m spacing, hard
#: coded, while the emitted graded-strip rings actually station 2-5 m
#: apart (measured KCLT: 585 of 985 arc rows at a 2-5 m span, only 16
#: beyond 20 m).  At 3 m the true blind spot is twenty times the constant,
#: so the reader was judging pure emit rounding as a curvature violation.
#:
#: THE DERIVATION.  With ``change = (z_c - z_b)/dn - (z_b - z_a)/dp`` and
#: each node value carrying at most ``q/2`` of rounding, the worst-case
#: rounding contribution to ``change`` is
#:     q/2 * (1/dp + 1/dn + 1/dp + 1/dn) = q * (1/dp + 1/dn).
#: ``q`` is the way's OWN emit quantum — ``_pair_quant_noise_m``, the same
#: envelope the abeam reader grants — so there is one derivation and no
#: second constant.
#: The GRADE materiality floor (owner convergence guard 2026-08-02: a
#: grade residual under 0.01 pp is PASS-with-residual, never a row) —
#: the same figure the v2 law table carries as ``emit.materiality.grade``
#: and ``verify/pads.py`` / ``verify/no_step.py`` apply.  Added to the
#: rate readers' blind spot 2026-09-06 (RULINGS 2026-09-06u): a CYXY
#: no_step §1.2 station read 8e-6 over its allowance plus the rounding
#: blind spot, a knife-edge below materiality.
GRADE_MATERIALITY = 0.0001


def _rate_row_site(ll_to_m, pt_a, pt_c) -> Tuple[Optional[float],
                                                  Optional[float]]:
    """THE PAIR MIDPOINT of a RATE row, in lat/lon (owner RULINGS
    2026-09-12aj (a)).

    The three rate/arc readers (``strip_arc``, ``raoa``,
    ``airside_no_step``'s §1.2 half) work in the census's metre frame and
    used to build their rows with no ``lat``/``lon`` at all — so
    ``run_checks``'s fallback stamped each one with the CENTROID OF THE
    RING it was found on.  At LEMD that put 36 rows of apron ``pav12`` on
    one coordinate 560 m from the 220 m wall they had actually found, and
    a whole round of attribution went looking in the wrong place.  A
    reader that knows where its row is says so."""
    inv = getattr(ll_to_m, "inverse", None)
    if inv is None:                                        # pragma: no cover
        return (None, None)
    la, lo_a = inv(float(pt_a[0]), float(pt_a[1]))
    lc, lo_c = inv(float(pt_c[0]), float(pt_c[1]))
    return (0.5 * (la + lc), 0.5 * (lo_a + lo_c))


def _rate_reader_blind_spot(way: "Way", dp: float, dn: float) -> float:
    """Grade-change reading below which a rate row is pure emit rounding
    (plus the grade materiality floor, ``GRADE_MATERIALITY``)."""
    q = _pair_quant_noise_m(way)
    if q < SLOPED_QUAD_ROUNDING_NOISE_M:
        q = SLOPED_QUAD_ROUNDING_NOISE_M
    if dp < 1e-9 or dn < 1e-9:
        return float("inf")
    return q * (1.0 / dp + 1.0 / dn) + GRADE_MATERIALITY


#: Rounding for the physical-site key the strip readers dedupe on (mm).
_SITE_KEY_DP = 3


def _site_key(*pts) -> tuple:
    """Identity of a physical STATION SITE, order-independent.

    THE DOUBLE-COUNT (2026-08-05, verdict (d)).  Adjacent graded-strip
    band pieces share their whole common boundary chain, so every
    consecutive vertex pair on that chain belongs to BOTH rings and the
    per-way readers below counted the SAME physical site once per way.
    Measured KCLT: strip_abeam 847 rows over 433 distinct sites (414 of
    them carried by more than one way) = x1.96; strip_arc 985 over 517 =
    x1.91.  The law is about the SURFACE, and the surface has one station
    there — the no-stacked-nodes invariant guarantees the shared vertices
    are ONE node with ONE value, so the second reading is arithmetically
    identical, never independent evidence.
    """
    return tuple(sorted((round(x, _SITE_KEY_DP), round(y, _SITE_KEY_DP))
                        for (x, y) in pts))


def _natural_bank(natural_shore_ll, ll_to_m):
    """Q52 (owner, under RULINGS 2026-10-20k): the published natural-shore
    wedges, where the strip and end laws yield — the verify reading
    (``auto_patch_v2.verify.strips.natural_shore_geometry``)."""
    if not natural_shore_ll:
        return None
    from auto_patch_v2.verify.strips import natural_shore_geometry
    return natural_shore_geometry(natural_shore_ll, ll_to_m, runway_edge_tie_law())


def _in_bank(bank, *pts) -> bool:
    from shapely.geometry import Point as _Pt
    return bank is not None and any(bank.covers(_Pt(x, y)) for x, y in pts)


def _check_strip_arc_rate(ways: List[Way], nodes, ll_to_m,
                          natural_shore_ll: Optional[list] = None
                          ) -> Tuple[List[Violation], int, int]:
    """§A3(b) twin — strip stations whose GRADE CHANGE along the runway
    axis outruns the strip's rate-of-change law.

    ICAO Annex 14 §3.4.14 is qualitative ("as gradual as practicable"),
    so the ICAO rate is the PROVISIONAL operationalization flagged on the
    ruleset (owner question 2); FAA AC §3.16.5 item 5 gives ±2 % per
    100 ft (30.5 m).  Both come from ``grade_law.strip_longitudinal_law``
    — the same call the emitter's clamp makes."""
    if _strip_longitudinal_law is None or _strip_longitudinal_breaches is None:
        return [], 0, 0
    groups = _runway_strip_groups(ways, nodes, ll_to_m, with_ref=True)
    if not groups:
        return [], 0, 0
    owned, junction = _pavement_edge_junction_nids(ways)
    bank = _natural_bank(natural_shore_ll, ll_to_m)
    out: List[Violation] = []
    n_stations = 0
    hit_ways: set = set()
    seen_sites: set = set()     # one row per physical site (see _site_key)
    for w in ways:
        if w.role != _STRIP_LONGITUDINAL_ROLE:
            continue
        closed = len(w.nids) > 1 and w.nids[0] == w.nids[-1]
        nn = w.nids[:-1] if closed else w.nids
        pts, zs = [], []
        ok = True
        for k, nid in enumerate(nn):
            if nid not in nodes:
                ok = False
                break
            pts.append(ll_to_m(*nodes[nid]))
            zs.append(w.elevs[k] if k < len(w.elevs) else None)
        if not ok or len(pts) < 3:
            continue
        for ref, (rings, axis, code, _length, letter) in groups:
            inside = [_strip_station_inside(px, py, rings[0])
                      for px, py in pts]
            if not any(inside):
                continue
            cap, arc_rate = _strip_longitudinal_law(
                code, letter, _ACTIVE_RULESET)
            if not arc_rate:
                continue
            # RULINGS 2026-10-26n: the strip along a steep runway follows
            # its yielded curves (the generator's ``strip_arc_rate_per_m``)
            arc_rate = max(arc_rate, _curve_rate_of(ref))
            for run in _strip_station_runs(pts, axis, inside,
                                           closed):
                s = [pts[i][0] * axis[0] + pts[i][1] * axis[1] for i in run]
                z = [zs[i] for i in run]
                n_stations += max(0, len(run) - 2)
                for k in _strip_longitudinal_breaches(
                        s, z, cap, arc_rate):
                    if k <= 0 or k >= len(run) - 1:
                        continue
                    a, b, c = run[k - 1], run[k], run[k + 1]
                    if zs[a] is None or zs[b] is None or zs[c] is None:
                        continue
                    if junction((nn[a], nn[b], nn[c]), owned):
                        continue      # a pavement-edge junction (end_lip, #763 phase 8)
                    if _in_bank(bank, pts[a], pts[b], pts[c]):
                        continue      # the natural-shore bank yields (Q52)
                    dp = abs(s[k] - s[k - 1])
                    dn = abs(s[k + 1] - s[k])
                    if dp < 1e-6 or dn < 1e-6:
                        continue
                    change = abs((float(zs[c]) - float(zs[b])) / dn
                                 - (float(zs[b]) - float(zs[a])) / dp)
                    allowed = arc_rate * 0.5 * (dp + dn)
                    if change - allowed <= _rate_reader_blind_spot(
                            w, dp, dn):
                        continue        # PASS-with-residual
                    _site = _site_key(pts[a], pts[b], pts[c])
                    if _site in seen_sites:
                        continue    # same physical station, another band
                    seen_sites.add(_site)
                    hit_ways.add(w.wid)
                    # THE SEPARATION THE ``de`` IS TAKEN OVER (12aj (b)):
                    # ``de_m`` spans a -> c, which is dp + dn.  The half
                    # span the ALLOWANCE is computed at is the rate law's
                    # own averaging term and is not this row's geometry;
                    # publishing it as ``distance_m`` made every implied
                    # grade read 2x, and the cockpit block's weld and
                    # cliff rules both read ``distance_m``.
                    _lat, _lon = _rate_row_site(ll_to_m, pts[a], pts[c])
                    out.append(Violation(
                        grade_pct=100.0 * change,
                        excess_pct=100.0 * (change - allowed),
                        distance_m=dp + dn,
                        de_m=abs(float(zs[c]) - float(zs[a])),
                        way_a=w, way_b=w, pt_a=pts[a], pt_b=pts[c],
                        elev_a=float(zs[a]), elev_b=float(zs[c]),
                        lat=_lat, lon=_lon))
    out.sort(key=lambda v: -v.grade_pct)
    return out, n_stations, len(hit_ways)


def _check_resa_transverse_grade(ways: List[Way], nodes, ll_to_m,
                                 road_cap_governs_ll: Optional[list] = None,
                                 end_profile_yields_ll: Optional[list] = None,
                                 natural_shore_ll: Optional[list] = None
                                 ) -> Tuple[List[Violation], int, int]:
    """§A1 twin — the END-corridor ACROSS-corridor grade, a family
    NOTHING read before (the count therefore RISES on first sight; that
    is the honest-count law, not a regression).

    Population: ground vertices inside either END corridor ring
    (``_runway_strip_groups`` rings 1 and 2 — the same footprint the
    emitter's law uses).  Each consecutive pair whose separation is
    predominantly ACROSS the extended centreline is judged against
    ``grade_law.resa_transverse_band`` at its own distance beyond the
    end: FAA Table 3-6 S-3 inside the 61 m near zone, ±5 % beyond
    (Fig 3-35); ICAO §3.5.11 ±5 % throughout.

    ROAD CAP GOVERNS (owner RULINGS 2026-10-02ag (2)): a pair with a node
    under a mapped-road ribbon (sidecar ``road_cap_governs``) is the
    road's — the strip's transverse tie is withdrawn there and no row is
    read (``verify.strips.resa_transverse``, the same set)."""
    if _resa_transverse_band is None:
        return [], 0, 0
    groups = _runway_strip_groups(ways, nodes, ll_to_m)
    if not groups:
        return [], 0, 0
    cap_geom = None
    if road_cap_governs_ll or end_profile_yields_ll or natural_shore_ll:
        from auto_patch_v2.verify.strips import end_exempt_geometry
        cap_geom = end_exempt_geometry(
            road_cap_governs_ll, end_profile_yields_ll, ll_to_m,
            runway_edge_tie_law(), natural_shore_ll)
    from shapely.geometry import Point as _Pt
    out: List[Violation] = []
    n_pairs = 0
    hit_ways: set = set()
    for w in ways:
        if w.role != _STRIP_LONGITUDINAL_ROLE:
            continue
        nn = (w.nids[:-1] if len(w.nids) > 1 and w.nids[0] == w.nids[-1]
              else w.nids)
        pts, zs = [], []
        ok = True
        for k, nid in enumerate(nn):
            if nid not in nodes:
                ok = False
                break
            pts.append(ll_to_m(*nodes[nid]))
            zs.append(w.elevs[k] if k < len(w.elevs) else None)
        if not ok or len(pts) < 2:
            continue
        allow = max(_pair_quant_noise_m(w), SLOPED_QUAD_ROUNDING_NOISE_M)
        for rings, axis, _code, length, letter in groups:
            ux, uy = axis
            px, py = -uy, ux
            # The corridor rings' own along-axis origin: ring 1 is the
            # approach end (s < 0), ring 2 the departure end (s > L).
            for ring_idx in (1, 2):
                if ring_idx >= len(rings):
                    continue
                ring = rings[ring_idx]
                inside = [_strip_station_inside(qx, qy, ring)
                          for qx, qy in pts]
                if not any(inside):
                    continue
                for a in range(len(pts) - 1):
                    b = a + 1
                    if not (inside[a] and inside[b]):
                        continue
                    if zs[a] is None or zs[b] is None:
                        continue
                    dx = pts[b][0] - pts[a][0]
                    dy = pts[b][1] - pts[a][1]
                    along = abs(dx * ux + dy * uy)
                    across = abs(dx * px + dy * py)
                    if across <= along or across < 1.0:
                        continue        # the LONGITUDINAL skirt law's pair
                    if cap_geom is not None and (cap_geom.covers(_Pt(*pts[a]))
                                                 or cap_geom.covers(_Pt(*pts[b]))):
                        continue        # the road's (2026-10-02ag (2))
                    n_pairs += 1
                    # distance beyond the end, from the nearer endpoint
                    s_mid = 0.5 * ((pts[a][0] + pts[b][0]) * ux
                                   + (pts[a][1] + pts[b][1]) * uy)
                    beyond = (abs(s_mid) if ring_idx == 1
                              else max(0.0, s_mid - length))
                    _min_down, max_abs = _resa_transverse_band(
                        beyond, letter, _ACTIVE_RULESET)
                    if not max_abs:
                        continue
                    dz = abs(float(zs[b]) - float(zs[a]))
                    if dz <= max_abs * across + allow:
                        continue
                    hit_ways.add(w.wid)
                    out.append(Violation(
                        grade_pct=100.0 * dz / across,
                        excess_pct=100.0 * (
                            dz - max_abs * across - allow) / across,
                        distance_m=across, de_m=dz,
                        way_a=w, way_b=w, pt_a=pts[a], pt_b=pts[b],
                        elev_a=float(zs[a]), elev_b=float(zs[b])))
    out.sort(key=lambda v: -v.grade_pct)
    return out, n_pairs, len(hit_ways)


def _check_raoa_rate(ways: List[Way], nodes, ll_to_m,
                     end_profile_yields_ll: Optional[list] = None
                     ) -> Tuple[List[Violation], int, int]:
    """§A4 twin — the RADIO ALTIMETER OPERATING AREA's rate of change
    (ICAO Annex 14 §3.8.4, ≤2 % per 30 m).

    A no-op under the FAA ruleset: the family does not exist there
    (``grade_law.raoa_footprint_ring`` returns ``None``), so KCLT reads
    zero rows by construction — jurisdictional fidelity, not a silent
    skip.  The reader walks the SAME rectangle the emitter clamps and
    reuses the §A3(b) rate machinery on that second footprint."""
    if _raoa_footprint_ring is None:
        return [], 0, 0
    groups = _runway_strip_groups(ways, nodes, ll_to_m)
    if not groups:
        return [], 0, 0
    rects = []
    for rings, axis, _code, length, _letter in groups:
        ux, uy = axis
        # The lateral ring's two ends ARE the thresholds in this frame.
        a_end = (rings[0][0][0] * 0.5 + rings[0][3][0] * 0.5,
                 rings[0][0][1] * 0.5 + rings[0][3][1] * 0.5)
        b_end = (rings[0][1][0] * 0.5 + rings[0][2][0] * 0.5,
                 rings[0][1][1] * 0.5 + rings[0][2][1] * 0.5)
        # Annex 14 §3.8.1: before a PRECISION approach end only — the
        # generator's end filter (``grade_law.raoa_applies``) on the class
        # the sidecar publishes; a patch predating it binds every end
        cls = _published_end_classes(a_end, b_end, ll_to_m) or ("pa", "pa")
        for thr, inward, c in ((a_end, (ux, uy), cls[0]), (b_end, (-ux, -uy), cls[1])):
            if _raoa_applies is not None and not _raoa_applies(c, _ACTIVE_RULESET):
                continue
            ring = _raoa_footprint_ring(thr, inward, _ACTIVE_RULESET)
            if ring:
                rects.append((ring, inward))
    if not rects:
        return [], 0, 0
    # RULINGS 2026-10-15j: a station on a non-runway pavement's own lip is
    # that pavement's (``verify.strips.end_exempt_geometry``, one reading)
    lip_geom = None
    if end_profile_yields_ll:
        from auto_patch_v2.verify.strips import end_exempt_geometry
        lip_geom = end_exempt_geometry(None, end_profile_yields_ll, ll_to_m,
                                       _runway_end_profile_law()[0])
    from shapely.geometry import Point as _LipPt
    from auto_patch.config import get_ruleset as _get_ruleset
    rate = _get_ruleset(_ACTIVE_RULESET).raoa_max_grade_change_per_m
    if not rate:
        return [], 0, 0
    out: List[Violation] = []
    n_stations = 0
    hit_ways: set = set()
    seen_sites: set = set()     # one row per physical site (see _site_key)
    for w in ways:
        if w.role != _STRIP_LONGITUDINAL_ROLE:
            continue
        nn = (w.nids[:-1] if len(w.nids) > 1 and w.nids[0] == w.nids[-1]
              else w.nids)
        pts, zs = [], []
        ok = True
        for k, nid in enumerate(nn):
            if nid not in nodes:
                ok = False
                break
            pts.append(ll_to_m(*nodes[nid]))
            zs.append(w.elevs[k] if k < len(w.elevs) else None)
        if not ok or len(pts) < 3:
            continue
        for ring, inward in rects:
            inside = [_strip_station_inside(qx, qy, ring)
                      for qx, qy in pts]
            if sum(1 for f in inside if f) < 3:
                continue
            idx = [i for i, f in enumerate(inside) if f and zs[i] is not None]
            if len(idx) < 3:
                continue
            s = [pts[i][0] * inward[0] + pts[i][1] * inward[1] for i in idx]
            # lateral station (across the approach): the profile the §3.8.4
            # rate law reads runs ALONG the approach; two vertices whose
            # lateral separation exceeds their along separation are
            # cross-width neighbours, not consecutive profile stations
            # (M3a adjudication 2026-09-04: every over-cap triple at CYXY
            # (28/28) and SPLP (6/6) was such a hop; zero along-approach)
            t_lat = [-pts[i][0] * inward[1] + pts[i][1] * inward[0] for i in idx]
            z = [float(zs[i]) for i in idx]
            order = sorted(range(len(idx)), key=lambda k: s[k])
            s = [s[k] for k in order]
            t_lat = [t_lat[k] for k in order]
            z = [z[k] for k in order]
            src = [idx[k] for k in order]
            n_stations += max(0, len(s) - 2)
            for k in range(1, len(s) - 1):
                dp, dn = s[k] - s[k - 1], s[k + 1] - s[k]
                if dp < 1e-6 or dn < 1e-6:
                    continue
                if abs(t_lat[k] - t_lat[k - 1]) > dp or abs(t_lat[k + 1] - t_lat[k]) > dn:
                    continue    # a cross-width hop, not a profile step
                change = abs((z[k + 1] - z[k]) / dn - (z[k] - z[k - 1]) / dp)
                allowed = rate * 0.5 * (dp + dn)
                if change - allowed <= _rate_reader_blind_spot(w, dp, dn):
                    continue
                if lip_geom is not None and any(
                        lip_geom.covers(_LipPt(*pts[src[j]])) for j in (k - 1, k, k + 1)):
                    continue
                _site = _site_key(pts[src[k - 1]], pts[src[k]],
                                  pts[src[k + 1]])
                if _site in seen_sites:
                    continue    # same physical station, another band
                seen_sites.add(_site)
                hit_ways.add(w.wid)
                # 12aj (a)/(b): the pair midpoint, and the FULL separation
                _lat, _lon = _rate_row_site(
                    ll_to_m, pts[src[k - 1]], pts[src[k + 1]])
                out.append(Violation(
                    grade_pct=100.0 * change,
                    excess_pct=100.0 * (change - allowed),
                    distance_m=dp + dn, de_m=abs(z[k + 1] - z[k - 1]),
                    way_a=w, way_b=w,
                    pt_a=pts[src[k - 1]], pt_b=pts[src[k + 1]],
                    elev_a=z[k - 1], elev_b=z[k + 1],
                    lat=_lat, lon=_lon))
    out.sort(key=lambda v: -v.grade_pct)
    return out, n_stations, len(hit_ways)


#: Roles the §B3 drainage MINIMUM is read on — DERIVED FROM THE LAW, never
#: typed here.  Building pads are excluded by owner law
#: (``TERMINAL_PADS_SLOPE=False``) and terrace panels by the open owner
#: question 4; both exclusions live in ``grade_law.drainage_minimum_grade``,
#: so this set only chooses WHICH emitted ways to walk.
#:
#: IT USED TO BE A HAND-TYPED TUPLE, and it was wrong (fix cycle 2 item 5,
#: verdict (d) BROKEN INSTRUMENT): ``("apron", "stand", "groundside",
#: "parking")``.  Of those four literals exactly ONE — ``apron`` — is a role
#: this engine ever emits.  ``stand``, ``groundside`` and ``parking`` are not
#: in ``layout.ROLE_*`` at all; the emitted landside role is
#: ``groundside_pavement``.  So the walk skipped every groundside way and the
#: GROUNDSIDE HALF OF §B3 NEVER FIRED — the law had a 1.0 % minimum
#: (``GROUNDSIDE_MIN_DRAINAGE_GRADE``) and its twin was reading a role set
#: that could not match it.  Structurally silent: an empty walk and a
#: compliant walk report the same zero.
#:
#: The law already owns the answer in two frozensets.  Deriving from them
#: is the single-source fix: emitter and validator cannot disagree about
#: WHICH surfaces the minimum is read on, the same way
#: ``drainage_minimum_shortfall`` already makes them agree about HOW FLAT
#: is too flat.
#:
#: THE GROUNDSIDE HALF IS NOW EMPTY BY LAW, not by drift (owner 2026-08-14,
#: RULINGS "DRAINAGE RULING SCOPE CLARIFIED": the family "retires only
#: where it demanded curvature ON taxiway/road/groundside pavement
#: surfaces").  ``grade_law._DRAINAGE_MIN_GROUNDSIDE_ROLES`` is the empty
#: set, so this walk is the APRON half alone — which did NOT retire: FAA
#: §5.9.1.1's 0.5 % is a cited authority number, and it still binds at
#: every FAA airport (a no-op under ICAO, which states none).
#:
#: Read ``RETIRED_LAWS`` before concluding anything from a zero here: the
#: two ways this family can print zero on landside pavement — the law
#: exempts it, or the walk lost it — are indistinguishable in the output,
#: and this repo has now seen both.
_DRAINAGE_MIN_ROLES = frozenset(
    _LAW_DRAIN_MIN_APRON_ROLES) | frozenset(_LAW_DRAIN_MIN_GS_ROLES)


def _check_drainage_minimum(ways: List[Way], nodes, ll_to_m
                            ) -> Tuple[List[Violation], int, int]:
    """§B3 twin — surfaces FLATTER than their drainage minimum.

    FAA §5.9.1.1 mandates a minimum 0.5 % apron gradient; ICAO §3.13.4 is
    qualitative and states no number, so the apron half is a no-op at
    every ICAO airport.  The groundside minimum is region-invariant and
    PROVISIONAL (owner question 3).

    Reported as a SHORTFALL: ``grade_pct`` is the measured grade,
    ``excess_pct`` how far below the minimum it sits.  Runs shorter than
    the materiality floor are not read — a 1 m puddle is not a drainage
    defect."""
    if _drainage_minimum_grade is None:
        return [], 0, 0
    out: List[Violation] = []
    n_pairs = 0
    hit_ways: set = set()
    for w in ways:
        if w.role not in _DRAINAGE_MIN_ROLES:
            continue
        low = _drainage_minimum_grade(w.role, _ACTIVE_RULESET)
        if not low:
            continue
        nn = (w.nids[:-1] if len(w.nids) > 1 and w.nids[0] == w.nids[-1]
              else w.nids)
        pts, zs = [], []
        ok = True
        for k, nid in enumerate(nn):
            if nid not in nodes:
                ok = False
                break
            pts.append(ll_to_m(*nodes[nid]))
            zs.append(w.elevs[k] if k < len(w.elevs) else None)
        if not ok or len(pts) < 2:
            continue
        for a in range(len(pts) - 1):
            b = a + 1
            if zs[a] is None or zs[b] is None:
                continue
            dist = math.hypot(pts[b][0] - pts[a][0], pts[b][1] - pts[a][1])
            if dist < _DRAINAGE_MIN_RUN_M:
                continue
            n_pairs += 1
            grade = abs(float(zs[b]) - float(zs[a])) / dist
            short = _drainage_minimum_shortfall(grade, w.role, _ACTIVE_RULESET)
            if short <= 0.0:
                continue
            hit_ways.add(w.wid)
            out.append(Violation(
                grade_pct=100.0 * grade, excess_pct=100.0 * short,
                distance_m=dist, de_m=abs(float(zs[b]) - float(zs[a])),
                way_a=w, way_b=w, pt_a=pts[a], pt_b=pts[b],
                elev_a=float(zs[a]), elev_b=float(zs[b])))
    out.sort(key=lambda v: -v.excess_pct)
    return out, n_pairs, len(hit_ways)


#: Minimum run (m) over which the drainage minimum is read.  Below it the
#: 0.01 m emit quantum dominates the measured grade (0.01/2 m = 0.5 %,
#: exactly the FAA minimum), so a shorter pair says nothing about
#: drainage.
_DRAINAGE_MIN_RUN_M = 5.0


# ══════════════════════════════════════════════════════════════════════
# THE RUNWAY CROWN — the KEPT drainage law's census reader
# ══════════════════════════════════════════════════════════════════════
# WHY THIS FAMILY EXISTS (S7 escalation, ruled 2026-08-14).  RULINGS
# 2026-08-13b retired the drainage minimum with the owner's rationale
# "only runways get a crown, the rest can be flat for the sim", and the
# 2026-08-14 scope clarification KEEPS the runway crown as law.  It had
# NO census reader: a runway emitted dead flat against a declared 0.30 m
# crown drop censused ZERO rows, because the only crown-aware reader is
# the within-shape pair law, which re-centres each pair's budget on the
# DESIGNED crown (``grade_law.crown_pair_offset``) and then judges the
# residue against the runway's own transverse CAP — and a 1 % crown sits
# inside a 1.5 % cap by construction.  The minimum was bound only where
# it is GENERATED (``tests/test_crown_minimum_bound.py``), which is
# exactly the half of "every reg generation-binding with twins" this
# campaign does not accept alone.
#
# WHAT THE LAW SOURCE IS, and it is NOT a global constant.  The rate
# comes from the ruleset (``grade_law.runway_crown_rate`` — at least
# ``runway_transverse_min``, never above ``runway_transverse_max``), but
# the number that governs a NODE is the per-node DECLARED DROP the build
# resolved from it and exported in the axes sidecar (``crown_drops``,
# ``crown.runway_crown_drop_m`` → ``_rail_continuous_drops`` → the
# tile-seam taper).  Two lawful mechanisms REDUCE a node's drop below
# ``rate × half_width``: rail continuity (the crown may not spend budget
# the runway's own longitudinal profile needs) and the seam ramp (a
# crowned edge at a tile cut is a cliff).  A reader that re-derived
# ``rate × offset`` would therefore report the law's own relaxations as
# defects.  SO THE READER HONOURS THE DECLARATION — the same field the
# solver built to and the within-shape law already re-centres on.
#
# HOW THE CROWN IS EMITTED, which is what makes it readable at all: the
# runway RING carries the crowned surface (``z' − drop``) and the ridge
# is a separate ``o4_feature=crown_spine`` breakline at ``z'`` (the
# pre-crown spine profile).  ``crown_centerline`` is empty on every
# battery patch — the ring holds no ridge vertex — so the REALISED crown
# is the fall from the spine breakline to the ring node, and nothing but
# this reader looks at that pair.
#
# A MISSING DECLARATION IS ITS OWN CONDITION, never a silent zero (the
# S3 blindness verdict, applied before the family can acquire the
# defect): a runway shape NO node of which appears in the crown field
# has no relaxation record to honour, so its nodes are judged against
# the ruleset's own floor (``grade_law.transverse_minimum_for_role``),
# and only where that floor BINDS (``transverse_minimum_binds`` —
# ``CROWN_MINIMUM_BOUND_RUNWAYS``, owner d48bc0a).  Counted separately
# and printed.

#: The runway family — the roles the crown law governs.  Same two values
#: as ``MATERIALITY_RUNWAY_FAMILY_ROLES`` and ``flex_audit.RUNWAY_ROLES``.
_CROWN_RUNWAY_ROLES = frozenset({"runway", "runway_crossing"})

#: THE INTERSECTION EXEMPTION, cited not invented.  ICAO Annex 14
#: §3.1.19: the runway transverse "should not exceed 1.5 per cent or 2
#: per cent, as applicable, nor be less than 1 per cent EXCEPT AT RUNWAY
#: OR TAXIWAY INTERSECTIONS" (FAA Table 3-6 S-1 carries the same
#: exception).  ``runway_crossing`` IS the intersection surface in this
#: engine, so a node on one — or welded to one — is where the crown
#: minimum is expressly not required.  Such rows are still MEASURED and
#: still counted in the family; they are stamped ``out_of_scope`` so the
#: acceptance verdict does not adjudicate a row the law exempts.
_CROWN_INTERSECTION_ROLES = frozenset({"runway_crossing"})
_CROWN_OUT_OF_SCOPE = "runway_intersection"


def _nearest_ridge(px: float, py: float, spines):
    """``(distance_m, ridge_elev, foot_xy)`` — the nearest point on any crown-spine
    breakline, elevation interpolated ALONG the polyline (X-Plane renders
    a breakline linearly, so the interpolated value is the ridge height at
    that station, not an approximation of one).

    No search radius: the crown-spine ways ARE this airport's runway
    ridges, and a runway node's own ridge is the nearest one by
    construction.  An arbitrary cutoff would turn "the ridge is far
    away" into "no row", which is the silent-zero this family exists to
    remove — the distance is REPORTED on the row instead."""
    best_d, best_z, best_pt = float("inf"), None, None
    for pts in spines:
        for i in range(len(pts) - 1):
            ax, ay, az = pts[i]
            bx, by, bz = pts[i + 1]
            vx, vy = bx - ax, by - ay
            l2 = vx * vx + vy * vy
            t = 0.0 if l2 < 1e-12 else max(0.0, min(
                1.0, ((px - ax) * vx + (py - ay) * vy) / l2))
            qx, qy = ax + t * vx, ay + t * vy
            d = math.hypot(px - qx, py - qy)
            if d < best_d:
                best_d, best_z, best_pt = d, az + t * (bz - az), (qx, qy)
    return best_d, best_z, best_pt


def _check_runway_crown(ways: List[Way], nodes, ll_to_m,
                        crown_by_nid: Dict[str, float],
                        spine_ways: List[Way]
                        ) -> Tuple[List[Violation], int, int, int]:
    """``(violations, n_nodes, n_no_ridge, n_undeclared_shapes)`` — every
    runway cross-section that does NOT carry the crown its build declared
    (or, where nothing was declared, the ruleset's own floor).

    Reported as a SHORTFALL, the same shape ``_check_drainage_minimum``
    uses: ``grade_pct`` is the REALISED transverse grade from the ridge to
    the node, ``excess_pct`` how much of the required grade is missing,
    ``de_m`` the realised fall.  The allowance is ``_pair_quant_noise_m``
    on the runway — ridge and ring are both emitted per-node at the 0.01 m
    grid and the drop is quantised UP onto it, so a cm of round is not a
    flat runway."""
    if not ways:
        return [], 0, 0, 0
    spines = []
    for sw in spine_ways or []:
        pts = []
        for k, nid in enumerate(sw.nids):
            if nid not in nodes or k >= len(sw.elevs) or sw.elevs[k] is None:
                continue
            x, y = ll_to_m(*nodes[nid])
            pts.append((x, y, float(sw.elevs[k])))
        if len(pts) >= 2:
            spines.append(pts)
    # Nodes at a runway/taxiway INTERSECTION — the cited exception.
    xing_nids: set = set()
    for w in ways:
        if w.role in _CROWN_INTERSECTION_ROLES:
            xing_nids.update(w.nids)
    # THE FALLBACK RIDGE, for a patch that emitted no crown spine at all.
    # Absence of the breakline IS the finding — the crown was not emitted —
    # but a row still needs the node's lateral OFFSET to price a grade, and
    # that comes from the LAW's own runway axis (``runway_axis_and_width``,
    # the principal axis of the runway's emitted ring cloud, joined across
    # the fragments a tile cut or a crossing leaves), never a second idea
    # of where a runway's centreline is.
    axis_pts: Dict[str, list] = defaultdict(list)
    for w in ways:
        if w.role not in _CROWN_RUNWAY_ROLES:
            continue
        # OPEN vertex list: the closing repeat would weight one corner
        # twice and tilt the principal axis off the centreline.
        for nid in (w.nids[:-1] if len(w.nids) > 1 and w.nids[0] == w.nids[-1]
                    else w.nids):
            if nid in nodes:
                axis_pts[w.ref].append(ll_to_m(*nodes[nid]))
    axis_by_ref: Dict[str, tuple] = {}
    if _runway_axis_and_width is not None:
        for ref, pts in axis_pts.items():
            try:
                ax = _runway_axis_and_width(pts)
            except Exception:                          # pragma: no cover
                ax = None
            if ax:
                axis_by_ref[ref] = ax

    def _axis_offset(ref: str, px: float, py: float):
        """``(distance_m, foot_xy)`` to the law's own runway axis."""
        ax = axis_by_ref.get(ref)
        if not ax:
            return 0.0, (px, py)
        (ax0, ay0), (ax1, ay1) = ax[0], ax[1]
        vx, vy = ax1 - ax0, ay1 - ay0
        l2 = vx * vx + vy * vy
        if l2 < 1e-12:
            return 0.0, (px, py)
        t = ((px - ax0) * vx + (py - ay0) * vy) / l2
        foot = (ax0 + t * vx, ay0 + t * vy)
        return math.hypot(px - foot[0], py - foot[1]), foot

    # The ruleset's own floor, for shapes that declared nothing.
    floor = None
    if (_transverse_minimum_for_role is not None
            and _transverse_minimum_binds is not None
            and _transverse_minimum_binds("runway")):
        floor = _transverse_minimum_for_role("runway", _ACTIVE_RULESET)

    out: List[Violation] = []
    n_nodes = n_no_ridge = n_undeclared = 0
    for w in ways:
        if w.role not in _CROWN_RUNWAY_ROLES:
            continue
        nn = (w.nids[:-1] if len(w.nids) > 1 and w.nids[0] == w.nids[-1]
              else w.nids)
        declared = any(nid in crown_by_nid for nid in nn)
        if not declared:
            if floor is None:
                continue          # the crown minimum does not bind here
            n_undeclared += 1
        noise = _pair_quant_noise_m(w)
        for k, nid in enumerate(nn):
            if (nid not in nodes or k >= len(w.elevs)
                    or w.elevs[k] is None):
                continue
            x, y = ll_to_m(*nodes[nid])
            z = float(w.elevs[k])
            dist, ridge_z, foot = _nearest_ridge(x, y, spines)
            if ridge_z is None:
                # NO ridge geometry at all: the crown cannot have been
                # emitted, and the ABSENCE is the finding.  The offset
                # comes from the law's runway axis so the row still
                # carries a real cross-section; the realised fall is 0
                # because there is nothing above the node to fall from.
                dist, foot = _axis_offset(w.ref, x, y)
                ridge_z, realised = z, 0.0
                n_no_ridge += 1
            else:
                realised = ridge_z - z
            if declared:
                required = float(crown_by_nid.get(nid, 0.0))
            else:
                required = float(floor) * dist
            if required <= 0.0:
                continue          # uncrowned by declaration (or on the ridge)
            n_nodes += 1
            short = required - realised - noise
            if short <= 0.0:
                continue
            span = max(dist, SHARED_VERTEX_TOL_M)
            v = Violation(
                grade_pct=100.0 * realised / span,
                excess_pct=100.0 * short / span,
                distance_m=dist, de_m=abs(realised),
                way_a=w, way_b=w, pt_a=(x, y), pt_b=foot,
                elev_a=z, elev_b=float(ridge_z))
            if w.role in _CROWN_INTERSECTION_ROLES or nid in xing_nids:
                v.out_of_scope = _CROWN_OUT_OF_SCOPE
            out.append(v)
    out.sort(key=lambda r: -r.excess_pct)
    return out, n_nodes, n_no_ridge, n_undeclared


# ── DRAINAGE-SPINE LAW (owner field report 2026-08-02) ──────────
# "The drainage spine must be below the lower adjacent pavement."  The
# emitter half is ``grade_law.drainage_spine_envelope`` (consumed by
# ``gap_fill._spine_interval``, ``_freeze_spine_parent_specs`` and the
# post-projection re-clamp).  This reader takes the geometric form of the
# same statement — a spine vertex at or above the LOWER of its two nearest
# airside pavement edges dams the interior it is supposed to drain — and
# reports the shortfall against ``DRAINAGE_SPINE_MIN_FALL_M`` separately,
# because that constant is PROVISIONAL and must not silently become the
# pass/fail line.
# THE parent role set is the law's (``grade_law``), not a second copy —
# same statement, same population as ``gap_fill._airside_shapes``.
_SPINE_AIRSIDE_ROLES = _DRAINAGE_SPINE_PARENT_ROLES
_SPINE_PARENT_CELL_M = 40.0


def _scan_edges(px, py, rings, cand):
    """``[(distance, wid, edge_alt), …]`` for the candidate ring edges —
    distance to the ring, elevation LINEARLY INTERPOLATED along the
    nearest edge (the same metric ``gap_fill._spine_interval`` uses)."""
    out = []
    for (si, ei) in cand:
        wid, ring = rings[si]
        ax, ay, az = ring[ei]
        bx, by, bz = ring[(ei + 1) % len(ring)]
        vx, vy = bx - ax, by - ay
        l2 = vx * vx + vy * vy
        t = 0.0 if l2 < 1e-12 else max(0.0, min(
            1.0, ((px - ax) * vx + (py - ay) * vy) / l2))
        qx, qy = ax + t * vx, ay + t * vy
        out.append((math.hypot(px - qx, py - qy), wid, az + t * (bz - az)))
    return out


def _nearest_edge_alt_by_way(px, py, rings, grid, search_m=200.0):
    """The station's BOUNDING PARENTS, nearest first, as
    ``[(distance, wid, edge_alt), …]``.

    Selection is ``grade_law.drainage_spine_parents`` — the same function
    ``gap_fill._AirsideNearestIndex`` ranks with — so the emitter and this
    reader cannot pick different parents for the same station.

    THE SEARCH IS SOUND, which the previous grid walk was not: it stopped
    at the first cell ring holding two distinct ways, and a way whose
    nearest edge lies just outside that ring can be NEARER than one inside
    it.  Measured at HECA (2026-08-02): the true nearest parent at 67.31 m
    was missed and a 91.96 m one substituted, whose lower edge sat 0.85 m
    under the real one — one spine read 0.47 m ABOVE its "lower" pavement
    when against its real parents it is 0.38 m BELOW.  Scanning cells
    ``±k`` about the station's own cell covers every geometry within
    ``k·r`` of the station (the station is at least ``k·r`` from the
    scanned region's boundary), so the answer is exact once the SECOND
    parent sits inside that radius; otherwise the reach doubles, and a
    station that outruns ``search_m`` falls back to the full scan rather
    than to a truncated answer."""
    r = _SPINE_PARENT_CELL_M
    reach = r
    cx, cy = int(px // r), int(py // r)
    while reach <= search_m:
        cand = set()
        k = max(1, int(reach // r))
        for dx in range(-k, k + 1):
            for dy in range(-k, k + 1):
                cand.update(grid.get((cx + dx, cy + dy), ()))
        picked = _drainage_spine_parents(
            [(d, wid, z) for d, wid, z in _scan_edges(px, py, rings, cand)])
        # SOUND once the second parent lies inside the guaranteed radius
        # (everything excluded is strictly beyond it).
        if len(picked) >= 2 and picked[1][0] <= k * r:
            return [(d, wid, z) for d, wid, z in picked]
        reach *= 2.0
    all_edges = [(si, ei) for si, (_wid, ring) in enumerate(rings)
                 for ei in range(len(ring))]
    return [(d, wid, z) for d, wid, z in _drainage_spine_parents(
        [(d, wid, z) for d, wid, z in _scan_edges(px, py, rings, all_edges)])]


#: The convergence-guard materiality floor for elevation classes (CLAUDE.md
#: "MATERIALITY FLOOR", 0.01 m).  A graded-handoff residual under it is a
#: PASS-with-residual and never a row; above it the census carries it.
_SPINE_HANDOFF_MATERIALITY_M = 0.01


def _spine_handoff_here(near, family_by_wid, bench_slope):
    """``(handoff_value | None, residual_m)`` for one interior spine station.

    F3c, the validator half.  ``near`` is this station's bounding parents as
    ``[(distance_m, wid, edge_alt), …]``; each parent's envelope offsets come
    from ``grade_law.drainage_spine_envelope`` at its own distance, and the
    composition is ``grade_law.drainage_spine_interval`` — the identical call
    ``gap_fill._spine_interval`` makes.  ``None`` means "no handoff applies
    here": either the law module is absent, a parent's family is unknown, or
    the two envelopes INTERSECT, in which case this reader's pre-F3c dam
    clause is untouched.
    """
    if _drainage_spine_interval is None or len(near) < 2:
        return None, 0.0
    per_parent = []
    for d, wid, edge in near[:2]:
        fam = family_by_wid.get(wid)
        if fam is None:
            return None, 0.0
        try:
            floor_off, ceil_off = _drainage_spine_envelope(
                fam[0], fam[1], fam[2], max(0.0, float(d)))
        except Exception:
            return None, 0.0
        per_parent.append((
            max(0.0, float(d)),
            None if floor_off is None else float(edge) + float(floor_off),
            None if ceil_off is None else float(edge) + float(ceil_off)))
    _lo, hi, residual, is_handoff = _drainage_spine_interval(
        per_parent, bench_slope=bench_slope)
    if not is_handoff:
        # An intersecting (or one-sided) interval — no handoff was composed.
        return None, 0.0
    return hi, float(residual)


# ══════════════════════════════════════════════════════════════════════
# APRON LATTICE MEMBRANE (spec heca-apron-round2 Amendment 1 §1b)
# ══════════════════════════════════════════════════════════════════════
# THE FAMILY THAT MAKES A VOID PRICEABLE.  Every other within-shape
# family reaches its pairs through RING ADJACENCY or a proximity sweep
# over emitted ring vertices.  A lattice node lies on NO ring — it is an
# interior anchor minted precisely because the apron's interior had no
# vertices — so no existing family can discover its pairs, and a region
# with no pairs contributes no rows however wrong its surface is.  That
# blindness is the defect this whole round was written for: HECA shipped
# 247 m of cliff dropping 6.06 m at ZERO census rows.
#
# THE BUDGET IS THE SOLVER'S OWN, CARRIED.  The solve priced each lattice
# edge through ``classify_pair`` at the APRON'S own cap and published the
# pair with that budget in the sidecar.  This family checks the EMITTED
# membrane against that number rather than re-deriving a cap from a role
# table — a second derivation here is exactly the census-wrapper defect,
# and it could not be right anyway: the lattice's cap depends on the
# apron's own fan-ramp/lateral context, which only the solve holds.
#
# A published edge whose endpoints are not both emitted is SKIPPED and
# counted, never silently dropped: the emit decimators can remove a
# lattice vertex, and an unmatched edge is a missing measurement, not a
# pass.

#: How close an emitted node must be to a published lattice endpoint to
#: BE it.  The canonical registry interns within ``SHARED_VERTEX_TOL_M``
#: and emit rounds lat/lon, so this is the same identity every other
#: sidecar-joined family uses.
_LATTICE_JOIN_TOL_M = SHARED_VERTEX_TOL_M


def _check_apron_lattice_membrane(
        lattice_edges_ll, lattice_ways, ways, nodes, ll_to_m
) -> Tuple[List[Violation], int, int]:
    """``(violations, n_checked, n_unmatched)``.

    A violation is an emitted lattice edge whose |Δz| exceeds the budget
    the SOLVE priced it at.  ``n_unmatched`` counts published edges an
    endpoint of which no emitted node carries — reported beside the
    count, because a dropped vertex is a lost measurement.

    ONE IMPLEMENTATION, TWO FAMILIES.  The AIRSIDE NO-STEP family
    (RULINGS 2026-08-27) prices its sidecar publication by exactly this
    rule — "solver publishes, census prices the same list" — so the body
    lives in :func:`_check_published_law_edges` and both families call
    it.  A second copy would be the census-wrapper defect in miniature:
    one law, two readers, nothing asserting they agree.
    """
    return _check_published_law_edges(
        lattice_edges_ll, lattice_ways, ways, nodes, ll_to_m)


def _check_published_law_edges(
        edges_ll, feature_ways, ways, nodes, ll_to_m, weld_nodes=None
) -> Tuple[List[Violation], int, int]:
    """``(violations, n_checked, n_unmatched)`` for ANY sidecar-published
    law-edge list of ``{"a", "b", "budget_m"}`` records.

    A violation is an emitted pair whose |Δz| exceeds the budget the
    SOLVE priced it at.  ``n_unmatched`` counts published edges an
    endpoint of which no emitted node carries — reported beside the
    count, because a dropped vertex is a lost measurement.

    ``weld_nodes`` (:func:`weld_widened_nodes`): what the pavement gave to
    weld to a misfit pad is the solve's own widening of that row
    (``constraints/weld_floor``) — ``delta`` over the record's ``dist_m``
    (the ROUTE distance the row was stated on) for a pair on a widened face,
    the contact's give for a pair naming one (:func:`_weld_give`).
    """
    lattice_edges_ll, lattice_ways = edges_ll, feature_ways
    if not lattice_edges_ll:
        return [], 0, 0
    # Emitted nodes that carry a value, indexed in metres.
    # The join population is the LATTICE WAYS FIRST (the open constrained
    # breaklines the emitter wrote — ``_parse_osm`` routes them to
    # ``feature_out``, never to ``ways``, so a ring-only population would
    # find none of them) and then every ordinary emitted ring, so a
    # lattice vertex that interned into a ring is still found.
    pts: List[Tuple[float, float, float, str]] = []
    alt_of: Dict[str, float] = {}
    way_of: Dict[str, "Way"] = {}
    for w in list(lattice_ways or []) + list(ways):
        for nid, a in zip(w.nids, (w.elevs or [None] * len(w.nids))):
            if a is None or nid not in nodes:
                continue
            alt_of.setdefault(nid, float(a))
            way_of.setdefault(nid, w)
    for nid, a in alt_of.items():
        lat, lon = nodes[nid]
        x, y = ll_to_m(lat, lon)
        pts.append((x, y, a, nid))
    if not pts:
        return [], 0, len(lattice_edges_ll)

    cell = max(1.0, _LATTICE_JOIN_TOL_M * 2.0)
    grid: Dict[Tuple[int, int], List[int]] = {}
    for k, (x, y, _a, _n) in enumerate(pts):
        grid.setdefault((int(x // cell), int(y // cell)), []).append(k)

    def _find(x, y):
        best = None
        cx, cy = int(x // cell), int(y // cell)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for k in grid.get((cx + dx, cy + dy), ()):
                    px, py, _a, _n = pts[k]
                    d = math.hypot(px - x, py - y)
                    if d <= _LATTICE_JOIN_TOL_M and (best is None
                                                     or d < best[0]):
                        best = (d, k)
        return None if best is None else best[1]

    out: List[Violation] = []
    n_checked = 0
    n_unmatched = 0
    for rec in lattice_edges_ll:
        try:
            a_ll = rec["a"]
            b_ll = rec["b"]
            budget = float(rec["budget_m"])
        except (KeyError, TypeError, ValueError):        # pragma: no cover
            n_unmatched += 1
            continue
        ax, ay = ll_to_m(float(a_ll[0]), float(a_ll[1]))
        bx, by = ll_to_m(float(b_ll[0]), float(b_ll[1]))
        ka, kb = _find(ax, ay), _find(bx, by)
        if ka is None or kb is None:
            n_unmatched += 1
            continue
        n_checked += 1
        za, zb = pts[ka][2], pts[kb][2]
        dz = abs(zb - za)
        wa = way_of.get(pts[ka][3])
        wb = way_of.get(pts[kb][3])
        # ── THE EMIT QUANTIZATION ENVELOPE (air1 attribution,
        # 2026-09-01) ────────────────────────────────────────────────
        # The published budget is a FULL-PRECISION number, but the
        # values priced here are the EMITTED ones — ``alt_abs`` at 2 dp
        # (``layout.py`` ``:.2f``) plus the junction-family weld
        # micro-steps.  Every sibling pair reader already grants that
        # envelope (``_pair_grade_allowance`` adds
        # ``_pair_quant_noise_m``; ``_check_plane_gradient`` adds
        # ``ELEV_ROUNDING_NOISE_M``; the rate readers use
        # ``_rate_reader_blind_spot``) — this reader priced the same
        # encoding with ZERO allowance, so a pair the solve landed
        # EXACTLY at budget minted a row about half the time purely
        # from the 0.01 m emit lattice (measured HECA 2026-09-01:
        # 540 of 969 capped ``airside_no_step`` rows within 0.01 m of
        # budget, p50 excess 5 mm).  ONE authority for the envelope:
        # the same ``_pair_quant_noise_m`` the within-shape law uses,
        # taken at the worse-encoded endpoint.
        noise = max((_pair_quant_noise_m(w) for w in (wa, wb)
                     if w is not None), default=ELEV_ROUNDING_NOISE_M)
        dist = math.hypot(bx - ax, by - ay)
        budget += _weld_give(weld_nodes, pts[ka][3], pts[kb][3],
                             float(rec.get("dist_m") or dist))
        excess = dz - budget
        if excess <= noise:
            continue
        grade = (100.0 * dz / dist) if dist > 1e-9 else 0.0
        cap = (100.0 * budget / dist) if dist > 1e-9 else None
        v = Violation(
            grade_pct=grade,
            excess_pct=(100.0 * excess / dist) if dist > 1e-9 else 0.0,
            distance_m=dist, de_m=dz,
            way_a=wa, way_b=wb,
            pt_a=(float(a_ll[0]), float(a_ll[1])),
            pt_b=(float(b_ll[0]), float(b_ll[1])),
            elev_a=za, elev_b=zb, cap_pct=cap)
        v.points_ll = True      # lat/lon points: no frame to map back
        v.lat = 0.5 * (float(a_ll[0]) + float(b_ll[0]))
        v.lon = 0.5 * (float(a_ll[1]) + float(b_ll[1]))
        out.append(v)
    return out, n_checked, n_unmatched


# ── THE AIRSIDE NO-STEP LAW (owner ruling RULINGS 2026-08-27) ────────
# ONE REGISTER, never a hand list (spec §1.1): the same
# ``enclaves.ENCLAVE_AIRSIDE_ROLES`` the solve enumerates its airside
# nodes from, so the two readers cannot price different pavement.
try:                                                    # pragma: no cover
    from harness.law_support.contiguity import (
        ENCLAVE_AIRSIDE_ROLES as _NO_STEP_AIRSIDE_ROLES)
except Exception:                                       # pragma: no cover
    _NO_STEP_AIRSIDE_ROLES = frozenset()

#: The role-less FEATURE classes that ARE airside membrane polylines
#: (spec §1.2, "lattice rows/columns, spine-station runs"): the emitted
#: open breaklines of the apron interior.  Ring sequences come from the
#: airside ROLE ways themselves.
_NO_STEP_POLYLINE_FEATURES: Tuple[str, ...] = (
    "apron_lattice", "apron_spine_station",
)


def _check_airside_no_step(no_step_edges_ll, feature_ways, ways, nodes,
                           ll_to_m, weld_nodes=None
                           ) -> Tuple[List[Violation], int, int]:
    """§1.1 — the LOCAL DIRECT-DISTANCE grade rows.

    ``(violations, n_checked, n_unmatched)``.  The population is EXACTLY
    the solve's own sidecar publication (spec §1.6, the
    ``apron_lattice_membrane`` precedent: solver publishes, census prices
    the same list — one law, one population), so this is
    :func:`_check_published_law_edges` with the no-step list.  A pair
    whose |Δz| exceeds ``cap x DIRECT distance`` is the step the ruling
    forbids — beyond what the solve itself widened the row by at a misfit
    pad's weld (``weld_nodes``, spec §57 (3) (ii-b)).
    """
    return _check_published_law_edges(
        no_step_edges_ll, feature_ways, ways, nodes, ll_to_m,
        weld_nodes=weld_nodes)


def _no_step_polylines(ways, feature_ways, nodes, ll_to_m):
    """``[(way, [(x, y), ...], [z, ...], closed), ...]`` — the airside
    membrane's own polylines (spec §1.2).

    Three classes, all emitted geometry, none re-derived: the apron
    LATTICE rows/columns and the spine-STATION runs (open breaklines,
    handed in as ``feature_ways``), and the RING SEQUENCES of every
    airside-role way.  A ring is genuinely cyclic, so its wrap-around
    triples are stations too.
    """
    out = []
    for w in list(feature_ways or []):
        pts, zs = [], []
        ok = True
        for k, nid in enumerate(w.nids):
            if nid not in nodes:
                ok = False
                break
            pts.append(ll_to_m(*nodes[nid]))
            zs.append(w.elevs[k] if k < len(w.elevs) else None)
        if ok and len(pts) >= 3:
            out.append((w, pts, zs, False))
    for w in list(ways or []):
        if w.role not in _NO_STEP_AIRSIDE_ROLES:
            continue
        nn = list(w.nids)
        closed = len(nn) > 1 and nn[0] == nn[-1]
        if closed:
            nn = nn[:-1]
        pts, zs = [], []
        ok = True
        for k, nid in enumerate(nn):
            if nid not in nodes:
                ok = False
                break
            pts.append(ll_to_m(*nodes[nid]))
            zs.append(w.elevs[k] if k < len(w.elevs) else None)
        if ok and len(pts) >= 3:
            out.append((w, pts, zs, closed))
    return out


def _check_airside_no_step_rate(ways, feature_ways, nodes, ll_to_m,
                                terrace_joints_m: Optional[list] = None
                                ) -> Tuple[List[Violation], int, int]:
    """§1.2 — the RATE-OF-CHANGE rows: airside membrane stations whose
    grade CHANGE per unit length outruns the aerodrome's vertical-curve
    rate.

    ``(violations, n_stations, n_ways)``.

    APRON TERRACE LOCKSTEP (06n / 07g): a station triple one of whose two
    segments crosses a DECLARED joint reads the joint's step, not a rate
    — the same rule ``auto_patch_v2/verify/no_step.py`` applies.  This
    was the last joint-blind reader: HECA 2026-09-07 (label-boundary
    joints, RULINGS 07g) returned 23 ``airside_no_step`` rows up to
    9.2 m, every one a ring triple straddling a declared 8-9 m joint the
    solve had priced no row across.

    THE MACHINERY IS THE STRIP FAMILY'S, EXTENDED — never forked (spec
    §1.2, "extend that machinery").  The rate comes from
    ``grade_law.airside_arc_rate_per_m`` (which IS the strip/runway
    constant, one source); the second-difference form, the per-row
    reader blind spot (``_rate_reader_blind_spot``) and the physical
    ``_site_key`` dedupe are the same three the ``strip_arc`` reader
    uses, for the same reasons.  ``max_slope`` is passed as infinite so
    only the ARC half of ``strip_longitudinal_breaches`` fires: the
    pointwise slope half is already every airside family's business, and
    counting it twice would be two instruments on one population.

    THE STATION COORDINATE is ARC LENGTH along the polyline — the direct
    analogue of the strip reader's along-axis coordinate, and the one an
    aircraft actually travels.
    """
    if (_strip_longitudinal_breaches is None
            or _airside_arc_rate_per_m is None):
        return [], 0, 0
    rate = _airside_arc_rate_per_m(_ACTIVE_RULESET)
    if not rate:
        return [], 0, 0
    out: List[Violation] = []
    n_stations = 0
    hit_ways: set = set()
    seen_sites: set = set()
    inf = float("inf")
    for (w, pts, zs, closed) in _no_step_polylines(
            ways, feature_ways, nodes, ll_to_m):
        # audit row 2 (RULINGS 2026-10-15l (1)): the ring's OWN rate — a
        # taxi-family way its letter's curve — through the generator's
        # accessor (``grade_law.airside_rate_per_m_for``)
        if _airside_rate_per_m_for is not None:
            # the strictest rate the ring can carry: the breach scan is a
            # superset, each triple is then judged at its own rate below
            rate = _airside_rate_per_m_for(w.tags.get("class") or w.tags.get("role"),
                                           w.tags.get("code_letter"), _ACTIVE_RULESET, 1.0)
        # RULINGS 2026-10-26n: a steep runway's ring reads its yielded curve
        # (``tables.airside_rate_per_m(yield_k_m=)``, the generator's)
        y_rate = _curve_rate_of(w.ref) if w.role in _CROWN_RUNWAY_ROLES else 0.0
        rate_w = max(rate, y_rate)
        idx = list(range(len(pts)))
        if closed:
            # The cyclic sequence, walked once with its two wrap triples.
            idx = idx + [0, 1]
        s = [0.0]
        for p in range(1, len(idx)):
            (xa, ya) = pts[idx[p - 1]]
            (xb, yb) = pts[idx[p]]
            s.append(s[-1] + math.hypot(xb - xa, yb - ya))
        z = [zs[i] for i in idx]
        n_stations += max(0, len(idx) - 2)
        for k in _strip_longitudinal_breaches(s, z, inf, rate_w):
            if k <= 0 or k >= len(idx) - 1:
                continue
            a, b, c = idx[k - 1], idx[k], idx[k + 1]
            if zs[a] is None or zs[b] is None or zs[c] is None:
                continue
            dp = abs(s[k] - s[k - 1])
            dn = abs(s[k + 1] - s[k])
            if dp < 1e-6 or dn < 1e-6:
                continue
            if terrace_joints_m and (
                    _terrace_step_allowance(terrace_joints_m, *pts[a], *pts[b]) > 0.0
                    or _terrace_step_allowance(terrace_joints_m, *pts[b], *pts[c]) > 0.0):
                continue                    # a declared step, read by its joint
            change = abs((float(zs[c]) - float(zs[b])) / dn
                         - (float(zs[b]) - float(zs[a])) / dp)
            # audit row 2: the taxiway's profile rate on a straight-on
            # triple, the strip rate round a ring corner (the generator's
            # own predicate, ``tables.airside_rate_per_m``)
            r_k = rate
            if _airside_rate_per_m_for is not None:
                from auto_patch_v2.constraints.no_step import turn_cos as _turn_cos
                r_k = max(y_rate, _airside_rate_per_m_for(
                    w.tags.get("class") or w.tags.get("role"), w.tags.get("code_letter"),
                    _ACTIVE_RULESET, _turn_cos(pts[a], pts[b], pts[c])))
            allowed = r_k * 0.5 * (dp + dn)
            if change - allowed <= _rate_reader_blind_spot(w, dp, dn):
                continue                    # PASS-with-residual
            site = _site_key(pts[a], pts[b], pts[c])
            if site in seen_sites:
                continue                    # one row per physical station
            seen_sites.add(site)
            hit_ways.add(w.wid)
            # 12aj (a)/(b): the pair midpoint, and the FULL separation
            _lat, _lon = _rate_row_site(ll_to_m, pts[a], pts[c])
            out.append(Violation(
                grade_pct=100.0 * change,
                excess_pct=100.0 * (change - allowed),
                distance_m=dp + dn,
                de_m=abs(float(zs[c]) - float(zs[a])),
                way_a=w, way_b=w, pt_a=pts[a], pt_b=pts[c],
                elev_a=float(zs[a]), elev_b=float(zs[c]),
                lat=_lat, lon=_lon))
    out.sort(key=lambda v: -v.grade_pct)
    return out, n_stations, len(hit_ways)


def _check_drainage_spine_below_pavement(
        spine_ways: List[Way], ways: List[Way], nodes, ll_to_m
) -> Tuple[List[Violation], int, int]:
    """``(violations, n_checked, n_short_of_fall)``.

    A violation is a spine vertex at or ABOVE the lower of its two nearest
    airside pavement edges (cap 0 — a dam, not an over-cap grade); the
    reported ``de_m`` is how far above.  ``n_short_of_fall`` counts the
    vertices that ARE below but by less than ``DRAINAGE_SPINE_MIN_FALL_M``
    — reported, never failed, while that constant is provisional."""
    if not spine_ways:
        return [], 0, 0
    rings: List[Tuple[str, List[Tuple[float, float, float]]]] = []
    parent_by_wid: Dict[str, "Way"] = {}
    # F3c: the ENVELOPE FAMILY of each parent, resolved through the law's own
    # ``drainage_spine_parent_family`` (the same call
    # ``gap_fill._parent_family_code`` makes) so the handoff this reader
    # prices is composed from the same per-parent bounds the emitter used.
    family_by_wid: Dict[str, tuple] = {}
    for w in ways:
        if w.role not in _SPINE_AIRSIDE_ROLES:
            continue
        parent_by_wid[w.wid] = w
        nn = (w.nids[:-1] if len(w.nids) > 1 and w.nids[0] == w.nids[-1]
              else w.nids)
        ring = []
        for k, nid in enumerate(nn):
            if nid not in nodes or k >= len(w.elevs) or w.elevs[k] is None:
                ring = []
                break
            x, y = ll_to_m(*nodes[nid])
            ring.append((x, y, float(w.elevs[k])))
        if len(ring) >= 3:
            rings.append((w.wid, ring))
            if _drainage_spine_parent_family is not None:
                # The runway code number keys off the shape's own longest
                # vertex chord — the emitter's proxy, no row-100 axis here.
                _long = None
                if w.role in ("runway", "runway_crossing"):
                    _long = 0.0
                    for _i in range(len(ring)):
                        for _j in range(_i + 1, len(ring)):
                            _d = math.hypot(ring[_j][0] - ring[_i][0],
                                            ring[_j][1] - ring[_i][1])
                            if _d > _long:
                                _long = _d
                family_by_wid[w.wid] = _drainage_spine_parent_family(
                    w.role, long_side_m=_long,
                    code_letter=w.tags.get("code_letter"))
    if len(rings) < 2:
        return [], 0, 0
    grid: Dict[Tuple[int, int], List[Tuple[int, int]]] = {}
    c = _SPINE_PARENT_CELL_M
    for si, (_wid, ring) in enumerate(rings):
        for ei in range(len(ring)):
            a = ring[ei]
            b = ring[(ei + 1) % len(ring)]
            x0, x1 = sorted((a[0], b[0]))
            y0, y1 = sorted((a[1], b[1]))
            for gx in range(int(x0 // c), int(x1 // c) + 1):
                for gy in range(int(y0 // c), int(y1 // c) + 1):
                    grid.setdefault((gx, gy), []).append((si, ei))
    out: List[Violation] = []
    n_checked = 0
    n_short = 0
    # THE SPINE'S HOST (lead ruling 2026-08-07, ``drainage_parents``): a
    # gap spine's nodes are NEW ids shared with nothing, so the node-sharing
    # resolver cannot answer for it.  Its host shape is the bounding
    # pavement THIS LAW already selected — tallied per spine way here and
    # stamped below, so ``row_roles``/``row_side`` report the host instead
    # of the airside-by-default '?' the way carries.  Reporting only:
    # nothing in the law reads a spine way's role.
    host_tally: Dict[str, Dict[str, int]] = {}
    _BENCH_SLOPE = 0.05  # gap_fill._RING_ALONG_BENCH_SLOPE, the band's
    #                       own maximum down slope (one number, both
    #                       readers; gap_fill asserts the twin below).
    try:
        from harness.law_support.contiguity import _RING_ALONG_BENCH_SLOPE
        _BENCH_SLOPE = float(_RING_ALONG_BENCH_SLOPE)
    except Exception:
        pass
    for w in spine_ways:
        # F3b cone geometry: the way's arclength and its two END PINS
        # (the nearest bounding edge's interpolated elevation at each
        # end station — the emitter's conformed boundary read).
        _pts = []
        for nid in w.nids:
            _pts.append(ll_to_m(*nodes[nid]) if nid in nodes else None)
        _spine_s = None
        _spine_ends = None
        if all(p is not None for p in _pts) and len(_pts) >= 2:
            _spine_s = [0.0]
            for (ax, ay), (bx, by) in zip(_pts, _pts[1:]):
                _spine_s.append(_spine_s[-1] + math.hypot(bx - ax, by - ay))
            _ends = []
            for j in (0, -1):
                nj = _nearest_edge_alt_by_way(
                    _pts[j][0], _pts[j][1], rings, grid)
                # An end grants a descent cone only when it is itself
                # CONFORMED (within the band margin of its edge) — the
                # emitter's own reach; a far end never conformed and
                # grants nothing.
                _ends.append(nj[0][2] if nj
                             and nj[0][0] <= _GAP_CONFORM_MARGIN_M
                             else None)
            _spine_ends = _ends
        for k, nid in enumerate(w.nids):
            if nid not in nodes or k >= len(w.elevs) or w.elevs[k] is None:
                continue
            px, py = ll_to_m(*nodes[nid])
            z = float(w.elevs[k])
            near = _nearest_edge_alt_by_way(px, py, rings, grid)
            if len(near) < 2:
                continue
            n_checked += 1
            tally = host_tally.setdefault(w.wid, {})
            tally[near[0][1]] = tally.get(near[0][1], 0) + 1
            lower = min(near[0][2], near[1][2])
            # F3b staged law (gap-conformance spec): within the
            # conformance margin of its nearest bounding pavement the
            # spine is PINNED to that edge's value (the owner's
            # conformance ruling) — a band station is judged against
            # its pin, never the dam clause; the dam clause owns the
            # INTERIOR.  Same stage, same distance, as the emitter's
            # ``grade_law.drainage_spine_envelope``.
            if near[0][0] <= _GAP_CONFORM_MARGIN_M:
                if abs(z - near[0][2]) > SHARED_VERTEX_TOL_M:
                    out.append(Violation(
                        grade_pct=0.0, excess_pct=0.0,
                        distance_m=near[0][0], de_m=z - near[0][2],
                        way_a=w, way_b=w, pt_a=(px, py), pt_b=(px, py),
                        elev_a=z, elev_b=near[0][2]))
                continue
            # F3b interior ceiling: max(lower − FALL, cone floor) — a
            # spine lawfully DESCENDING from its higher conformed end
            # spends distance above the lower edge; the cone (the
            # emitter's own descent bound from each end pin at the
            # bench slope) is the lawful allowance for that, and the
            # dam clause binds once the descent could have arrived.
            cones = []
            if _spine_s is not None and _spine_ends is not None:
                if _spine_ends[0] is not None:
                    cones.append(_spine_ends[0]
                                 - _BENCH_SLOPE * _spine_s[k])
                if _spine_ends[1] is not None:
                    cones.append(_spine_ends[1] - _BENCH_SLOPE
                                 * (_spine_s[-1] - _spine_s[k]))
            # The dam line stays the LOWER EDGE (MIN_FALL is provisional
            # and never the pass/fail line, per this family's charter);
            # a lawful descent from a CONFORMED end raises the ceiling
            # along its cone.
            ceiling = lower
            if cones:
                ceiling = max(ceiling, max(cones))
            # F3c — THE GRADED HANDOFF.  Where this station's two parents'
            # envelopes do NOT intersect (the higher parent's crater floor
            # above the lower parent's dam ceiling), the emitter no longer
            # takes the nearer parent's interval: it descends from one
            # authority to the other, and this reader prices that SAME value
            # from the SAME law call.  ``handoff`` raises the ceiling only —
            # a station that passes the dam clause today cannot newly fail —
            # and where the separation is too short for a lawful descent the
            # law's own ``residual`` becomes the row (never silent).
            handoff, residual = _spine_handoff_here(
                near, family_by_wid, _BENCH_SLOPE)
            if handoff is not None:
                ceiling = max(ceiling, handoff)
            if z > ceiling + 0.11:
                out.append(Violation(
                    grade_pct=0.0, excess_pct=0.0,
                    distance_m=near[0][0], de_m=z - ceiling,
                    way_a=w, way_b=w, pt_a=(px, py), pt_b=(px, py),
                    elev_a=z, elev_b=ceiling))
            elif residual > _SPINE_HANDOFF_MATERIALITY_M:
                # PASS-with-residual is the sub-materiality case; this one is
                # above the floor, so the census carries it.
                out.append(Violation(
                    grade_pct=0.0, excess_pct=0.0,
                    distance_m=near[0][0], de_m=residual,
                    way_a=w, way_b=w, pt_a=(px, py), pt_b=(px, py),
                    elev_a=z, elev_b=z - residual))
            elif z > lower - _DRAINAGE_SPINE_MIN_FALL_M:
                n_short += 1
    for w in spine_ways:
        tally = host_tally.get(w.wid)
        if not tally or w.tags.get("role") or w.tags.get(HOST_ROLE_TAG):
            continue
        # The MODAL nearest parent over the spine's own censused stations;
        # ties to the lowest way id, so the answer never depends on dict
        # iteration order.
        host_wid = sorted(tally, key=lambda k: (-tally[k], str(k)))[0]
        host = parent_by_wid.get(host_wid)
        if host is None:
            continue
        w.tags[HOST_WAY_TAG] = str(host_wid)
        w.tags[HOST_ROLE_TAG] = host.tags.get("role") or ""
        w.tags[HOST_SOURCE_TAG] = "drainage_parents"
        w.tags[HOST_SHARED_NODES_TAG] = "0"
    out.sort(key=lambda v: -v.de_m)
    return out, n_checked, n_short


# ── TRANSVERSE (cross-corridor) GRADE (owner field report 2026-08-02) ──
# The law already exists — ICAO Annex 14 Vol I §3.9.11 caps the taxiway
# TRANSVERSE slope (config.py, ``TAXI_MAX_TRANSVERSE_NARROW``: 2 % at code
# A/B, and at C–F it coincides with the 1.5 % longitudinal cap, i.e.
# isotropic) — but NOTHING read it unconditionally.  Within-shape pairs
# bound transverse slope only INCIDENTALLY, so wherever pair selection
# drops the spine-to-edge pair (baked pair caps, the route-leg floor,
# visibility) the cross-section is unbounded: the owner flew a 4.17 m
# step across a 38 m corridor at ZERO reported violations.  This is a
# READER, not a new law: perpendicular transects at ``_TRANSVERSE_STEP_M``
# stations along the sidecar centrelines, the pavement span bracketing the
# station, elevations interpolated along the crossed RING EDGES (X-Plane
# renders a boundary edge linearly, so a boundary hit's z is exact — no
# interior triangulation is modelled and none is claimed).
#
# COVERAGE, stated honestly: only pavement a taxi centreline actually
# crosses is censused (pure apron interior and off-axis fillets are NOT in
# the population), and stations 10 m apart on one shape are correlated —
# so both the station count and the distinct-shape count are reported.
_TRANSVERSE_STEP_M = 10.0
_TRANSVERSE_HALF_M = 80.0
_TRANSVERSE_MIN_WIDTH_M = 3.0
#: How far the priced span's nearest hit may sit from the axis.  A span
#: whose near side is further out than this is not the corridor the axis
#: runs down, so the law does not price it.  NAMED because the emitter
#: reads the SAME number: ``lateral_spine_nodes._SPAN_MAX_GAP_M`` inserts
#: the pair this rule selects, and two copies of a span rule drifting is
#: the census-wrapper defect class (twin:
#: ``tests/test_lateral_cross_section.py``).
_TRANSVERSE_MAX_GAP_M = 1.0

# ── THE AXIS-KIND SCOPE — THE GENERATOR'S OWN TARGET ROLES ────────────
# WHICH shapes an axis prices, imported from the pass that plants the
# cross-sections (``auto_patch.lateral_spine_nodes``) rather than typed
# here: one list, two readers, no drift.  A TAXI axis prices the taxi
# lateral pass's targets; a SERVICE axis prices the SERVICE pass's
# targets — "a truck route is not an aircraft spine" (the rule below),
# and its mirror, an aircraft spine does not price a service road.
#
# WHY THIS IS NOT COSMETIC (S7 escalation, ruled 2026-08-14).  The set
# used to be one flat ``{junction, service_junction, apron}`` with a
# service-axis filter through ``_GROUNDSIDE_ROLES`` — which intersects
# to ``{service_junction}``, i.e. ``service_road`` was priced by NOBODY.
# Meanwhile ``lateral_spine_nodes.insert_service_lateral_nodes`` plants
# aligned cross-section vertices on service_road edges from the
# truck-route spine and ``grade_graph`` binds them across the route at
# ``SERVICE_ROAD_MAX_TRANSVERSE`` (``service_road`` joins
# ``SOFT_VISIBILITY_ROLES`` under ``config.SVC_SPINE_FIRST``, default
# ON).  A GENERATION-BINDING CONSTRAINT WHOSE VALIDATOR READ NOTHING:
# the CYXY cross-road tear the emitter was built to make unrepresentable
# censused zero.  The cap itself never needed changing — it already
# resolves through ``_transverse_cap_for_seg_cap`` →
# ``config.transverse_cap_for_longitudinal_cap``, the one law source
# ``grade_graph._bake_edge`` binds with.
try:
    from harness.law_support.contiguity import (
        TAXI_AXIS_PRICED_ROLES as _LAT_TAXI_PRICED_ROLES,
        SERVICE_AXIS_PRICED_ROLES as _LAT_SERVICE_PRICED_ROLES,
    )
except Exception:                                      # pragma: no cover
    # The standalone (no-``auto_patch``) path this module keeps for every
    # constant it imports.  Kept in sync by
    # ``tests/test_lateral_cross_section.py``.
    _LAT_TAXI_PRICED_ROLES = frozenset({"junction", "service_junction",
                                        "apron"})
    _LAT_SERVICE_PRICED_ROLES = frozenset({"service_road",
                                           "service_junction"})
_TRANSVERSE_TAXI_ROLES = frozenset(_LAT_TAXI_PRICED_ROLES)
_TRANSVERSE_SERVICE_ROLES = frozenset(_LAT_SERVICE_PRICED_ROLES)
#: The union — WHICH shapes are gathered at all.  The per-axis scope
#: above decides which of them a given axis may censure.
_TRANSVERSE_ROLES = _TRANSVERSE_TAXI_ROLES | _TRANSVERSE_SERVICE_ROLES


# ── LATERAL CONTIGUITY (owner-confirmed FINAL 2026-08-02) ──────────────
# The VALIDATOR TWIN of ``groundside.apply_lateral_contiguity_law``, and the
# reason the pair is law rather than visibility (grade-law completeness
# standard, 2026-08-02: "our grade law must not allow us to GENERATE a patch
# that violates any of the region-appropriate regulations" — every
# requirement needs a generation-binding constraint AND its validator twin).
# The existing ``o4_grade_law`` / ``o4_grade_law_cap`` readers only trust the
# tag the build stamped: a piece the emitter FAILED to cap reads clean.  This
# check re-derives the law from the emitted geometry instead — at every
# station of every road-family way it takes the laterally-contiguous paved
# cross-section, asks the LAW for the strictest cap present
# (``grade_law.lateral_contiguity_cap`` — the same function the emitter
# used), and flags the station when the way's effective cap is looser.
_LATERAL_STEP_M = 5.0
_LATERAL_PROBE_M = 60.0
_LATERAL_GAP_TOL_M = 0.05
_LATERAL_MIN_MEMBER_M = 0.5
_LATERAL_ROAD_ROLES = frozenset({"service_road", "service_junction"})


def _check_lateral_contiguity(ways: List[Way], nodes, ll_to_m,
                              station_caps_ll: Optional[list] = None,
                              ) -> Tuple[List[Violation], int, int]:
    """``(violations, n_stations, n_shapes)`` — road-family stations whose
    laterally-contiguous cross-section holds a STRICTER class than the cap
    the way is validated at.

    The station walk is ``auto_patch.lateral_contiguity.station_caps`` — the
    SAME call the emitter makes, so this reader cannot census a station the
    emitter never saw.  ``de_m`` carries the cap excess so the worst
    offenders sort first.

    ── THE FOURTH READER (owner 2026-08-29, round-5 spec Amendment 9) ──
    ``station_caps_ll`` is the emitter's PUBLISHED per-station cap vector
    (sidecar ``station_caps``), and where it is present a station is
    priced against ITS OWN cap instead of the way-level
    ``o4_grade_law_cap``.  That is the whole fix: the cap authority lives
    at the station (Amendment 2), the emitter has three readers of the one
    derivation, and this is the fourth — never a re-derivation here.
    Without it a road that lawfully solves at 8 % on its free stations and
    1 % beside an apron reads as a violation at every free station:
    measured at the 5j ship arm, +100 rows at BOTH CYXY and SPJC.

    A patch with no ``station_caps`` key (an older build) DEGRADES
    DETERMINISTICALLY AND LOUDLY: the way-level cap is used exactly as
    before and the frame is printed once, so the number is never quietly
    from a different law than the reader thinks.
    """
    try:
        from shapely.geometry import Polygon
        from shapely.strtree import STRtree
        from harness.law_support.contiguity import (ROAD_ROLES, station_caps,
                                                   cap_at as _cap_at)
    except Exception:
        return [], 0, 0
    # The published vector in THIS reader's metre frame.  Absent key ⇒
    # empty ⇒ the way-level fallback, announced once.
    _pub_caps_m: list = []
    for _e in (station_caps_ll or []):
        try:
            _x, _y = ll_to_m(float(_e[0]), float(_e[1]))
            _pub_caps_m.append((_x, _y, float(_e[2])))
        except (TypeError, ValueError, IndexError):        # pragma: no cover
            continue
    if not _pub_caps_m:
        print("  [check_grade] lateral_contiguity: no sidecar "
              "'station_caps' — pricing every station at the WAY-level "
              "o4_grade_law_cap (pre-Amendment-9 frame).  A road solved "
              "per-station will over-report here.")
    rows = []
    for w in ways:
        if ROLE_GRADE_LIMITS.get(w.role) is None:
            continue
        nn = (w.nids[:-1] if len(w.nids) > 1 and w.nids[0] == w.nids[-1]
              else w.nids)
        ring = [ll_to_m(*nodes[n]) for n in nn if n in nodes]
        if len(ring) < 3:
            continue
        try:
            poly = Polygon(ring)
            if not poly.is_valid:
                poly = poly.buffer(0)
        except Exception:
            continue
        if poly.is_empty or poly.geom_type != "Polygon":
            continue
        rows.append((w, poly))
    if not rows:
        return [], 0, 0
    polys = [p for _w, p in rows]
    roles = [w.role for w, _p in rows]
    tree = STRtree(polys)
    # Clause (5): the runway-strip footprint law supersedes inside strips —
    # the SAME keepout the emitter skips its stations on, from the SAME law
    # geometry (``grade_law.runway_strip_wall_keepout_rings``).
    keepout = None
    strip_rings = _runway_strip_keepout_rings(ways, nodes, ll_to_m)
    if strip_rings:
        try:
            from shapely.ops import unary_union
            keepout = unary_union([Polygon(r) for r in strip_rings])
        except Exception:
            keepout = None
    out: List[Violation] = []
    n_stations = 0
    shapes_flagged = set()
    for i, (w, poly) in enumerate(rows):
        if w.role not in ROAD_ROLES:
            continue
        eff = _role_grade_limit(w, ROLE_GRADE_LIMITS.get(w.role) or 0.05)
        if eff is None:
            continue
        stations, caps = station_caps(poly, tree, polys, roles, i,
                                      keepout=keepout)
        for st, law_cap in zip(stations, caps):
            if st is None or law_cap is None:
                continue
            n_stations += 1
            # THE FOURTH READER: the cap this station was BUILT to.  The
            # accessor is the law's own (``lateral_contiguity.cap_at``),
            # so the join convention cannot drift from the emitter's.
            # BOTH SIDES FROM THE ONE DERIVATION.  ``law_cap`` above is
            # this reader's OWN re-walk, and that walk folds the
            # edge-contact term according to ``ROAD_CONTACT_CAP_SCOPE``
            # AS READ IN THIS PROCESS — which is not necessarily the
            # frame the patch was BUILT in (the census is a separate
            # process; the gate is env-scoped).  MEASURED at CYXY: the
            # same ON-arm patch censuses at 474 under the census
            # process's default and 334 under the build's own gate, the
            # whole 140-row ``lateral_contiguity`` family being the
            # difference.  That is the census-wrapper failure mode one
            # level deeper: not a missing key, a re-derivation under a
            # different law.
            #
            # So where the emitter PUBLISHED the station's cap, that IS
            # the law here — the fourth reader reads, it does not
            # re-derive — and the way's own limit is taken at the same
            # station.  Absent key ⇒ the re-walk, announced above.
            _built = eff
            _law_here = law_cap
            if _pub_caps_m:
                _pc = _cap_at(_pub_caps_m, float(st[0]), float(st[1]),
                              None)
                if _pc is not None:
                    _law_here = float(_pc)
                    _built = min(float(eff), float(_pc))
            if _built <= _law_here + 1e-12:
                continue
            law_cap = _law_here
            eff_here = _built
            shapes_flagged.add(w.wid)
            out.append(Violation(
                grade_pct=100.0 * eff_here,
                excess_pct=100.0 * (eff_here - law_cap),
                distance_m=0.0, de_m=eff_here - law_cap,
                way_a=w, way_b=w, pt_a=st, pt_b=st,
                elev_a=0.0, elev_b=0.0))
    out.sort(key=lambda v: -v.de_m)
    return out, n_stations, len(shapes_flagged)


def _axes_to_m(taxi_axes_ll: Optional[list], ll_to_m) -> Optional[list]:
    """The sidecar's taxi axes in the audit's METRE frame, SLOTS INTACT.

    THE SLOTS ARE THE READER'S CONTRACT.  ``law_context_from_sidecar``
    emits ``(pts, seg_caps, None, route_ordinal, is_service)``: the 4th
    slot is the builder's route ordinal (identity binding), the 5th is the
    sidecar's IS_SERVICE flag — a truck route is not an aircraft spine
    (``grade_graph._reads_service_spines``), and both metre-frame readers
    of that flag (``_grade_context_from_osm``'s ``Centerline.is_service``
    and ``_check_transverse_grade``'s ``_axis_is_svc``) resolve it by
    POSITION.

    This conversion used to truncate the tuple at 4, so the flag never
    arrived, every axis read as an aircraft spine, and the service-axis
    rule those readers each state never fired once.  The transverse law is
    the one that mints rows off it: a service axis stamped apron
    cross-sections it has no spine for (measured HECA, arms b6936ed /
    0c003ba after the road feed joined the graph — ``transverse::apron|
    apron`` 10 000 m 57 -> 185 and 69 -> 205, −500 m 62 -> 210 and
    54 -> 197; 555 rows over the four patches, every one traceable to a
    service axis).  A legacy 3- or 4-slot sidecar keeps its own length and
    reads as all-taxi, which is how it was graded.

    Degenerate (<2 point) axes are dropped, as they always were.
    """
    if not taxi_axes_ll:
        return None
    out: List[tuple] = []
    for entry in taxi_axes_ll:
        latlon_pts, cL, cT = entry[0], entry[1], entry[2]
        poly = [ll_to_m(lat, lon) for (lat, lon) in latlon_pts]
        if len(poly) < 2:
            continue
        if len(entry) < 4:
            out.append((poly, cL, cT))
        elif len(entry) < 5:
            out.append((poly, cL, cT, entry[3]))
        else:
            out.append((poly, cL, cT, entry[3], bool(entry[4])))
    return out


def _transverse_cap_for_seg_cap(cap_l: float) -> float:
    """The TRANSVERSE cap ``cT`` for a centreline segment whose emitted
    LONGITUDINAL cap is ``cap_l`` — the sidecar carries the longitudinal
    cap per segment, and the transverse cap is a pure function of the same
    role/letter (config.py ``taxi_transverse_cap_for_letter`` /
    ``SERVICE_ROAD_MAX_TRANSVERSE``): code A/B 3 %∥ → 2 %⊥, service road
    8 %∥ → 2 %⊥ (owner constant 2026-08-03), everything else ISOTROPIC
    (C–F 1.5 %).

    ONE LAW SOURCE (2026-08-08): the three branches live in
    ``auto_patch.config.transverse_cap_for_longitudinal_cap`` and this
    validator DELEGATES to them, as ``grade_graph._bake_edge`` and the
    emitter's cross-section pair budget do.  Cross-section pairs are now
    BOUND in the solve at this cap (priced ⟺ bound, LEAD RULINGS 2
    ruling 1), so a drifted second copy would bind one number and price
    another — the census-wrapper defect class, one law with two readers.
    The literal fallback below is the no-``auto_patch`` path this module
    already keeps for every other constant it imports."""
    if _transverse_cap_law is not None:
        return float(_transverse_cap_law(cap_l))
    if abs(cap_l - TAXI_MAX_GRADE_NARROW) < 1e-9:
        return TAXI_MAX_TRANSVERSE_NARROW
    if abs(cap_l - SERVICE_ROAD_MAX_GRADE) < 1e-9:
        return SERVICE_ROAD_MAX_TRANSVERSE
    return cap_l


try:
    from harness.law_support import transect as _TW
except Exception:                                      # pragma: no cover
    _TW = None


#: How far an emitted interpolated height may sit from the height the
#: solve BOUND before the span counts as broken by the emit stage.  The
#: decimation z-tolerance (spec AMENDMENT A1 section 8c); a collinear
#: insert is height-neutral by construction, which the walker's own twin
#: asserts, so anything above this came from a repair that MOVED the
#: boundary — needle drops, on-edge moves, sliver repairs, decimation.
BROKEN_BY_EMIT_TOL_M = 0.02


def transverse_bind_report(stations, xsection_spans):
    """``(priced, bound, unbound, broken, worst)`` — the lockstep line
    (spec section 12 + AMENDMENT A1 section 8c).

    ``stations`` are the census's own priced stations, walked on the
    EMITTED ring; ``xsection_spans`` are the spans the FINAL PROJECTION
    bound, walked on the ring it saw, carried in the sidecar.  They are
    joined on ``station_id`` — never by proximity — and every bound span
    is re-evaluated against the emitted heights: ``broken`` counts the
    ones the emit stage moved by more than ``BROKEN_BY_EMIT_TOL_M``.

    The number is the deliverable, not a verdict: it is what decides
    whether the topology-only emit repairs have to move ahead of the
    final projection ("nothing moves after the final projection", a
    separate spec).  This round REPORTS it."""
    priced = len(stations)
    if not xsection_spans:
        return priced, 0, priced, 0, 0.0
    by_id: dict = {}
    for sp in xsection_spans:
        try:
            by_id.setdefault(tuple(sp["station_id"])[:3], []).append(sp)
        except Exception:                              # pragma: no cover
            continue
    bound = broken = 0
    worst = 0.0
    for st in stations:
        # JOIN ON THE AXIS GEOMETRY (axis, segment, station) — the part
        # both readers derive from the SAME sidecar axes.  The shape
        # ordinal is reader-local (a way id here, a ring index there) and
        # deliberately stays out of the key; where one station prices two
        # shapes the nearest WIDTH disambiguates, and the width is a
        # property of the span, not of either reader's numbering.
        cands = by_id.get(tuple(st.station_id[:3])) or []
        if not cands:
            continue
        sp = min(cands, key=lambda q: abs(float(q.get("width_m", 0.0))
                                          - float(st.width_m)))
        bound += 1
        try:
            d = max(abs(float(st.z_lo) - float(sp["z_lo"])),
                    abs(float(st.z_hi) - float(sp["z_hi"])))
        except Exception:                              # pragma: no cover
            continue
        if d > BROKEN_BY_EMIT_TOL_M:
            broken += 1
            worst = max(worst, d)
    return priced, bound, priced - bound, broken, worst


def _transverse_span_budget(cap_l: float, width_m: float) -> float:
    """THE cross-section budget, from THE law function
    (``grade_law.transverse_span_budget_m``) — the same product the solve's
    cross-section binding uses (spec ``transverse-hyperplane-solve-spec.md``
    step 1, owner ruling 2026-08-21).  This reader adds its own encoding
    envelope on top; the law states the budget only.

    The literal fallback is the no-``auto_patch`` path this module keeps
    for every constant it imports, and it composes the SAME two factors
    through this module's own cap resolver."""
    if _transverse_span_budget_law is not None:
        return float(_transverse_span_budget_law(cap_l, width_m))
    return _transverse_cap_for_seg_cap(cap_l) * float(width_m)


def _check_transverse_grade(ways: List[Way], nodes, ll_to_m, taxi_axes,
                            terrace_joints_m: Optional[list] = None,
                            stations_out: Optional[list] = None
                            ) -> Tuple[List[Violation], int, int, int]:
    """``(violations, n_stations, n_rows, n_shapes)`` — every censused
    corridor cross-section steeper than its transverse cap.

    THE STATION SET IS NOT THIS READER'S OWN (spec
    ``transverse-hyperplane-solve-spec.md`` step 2, owner ruling
    2026-08-21).  Where the walk used to live inline here it now comes
    from ``auto_patch.transect_walk.walk_transects`` — the ONE walker the
    solve's cross-section binding reads too, because the owner moved this
    family into the solve and a bound span that is not a priced station
    buys nothing.  Two walks cannot be asserted equal by comparing
    constants; one walk is equal by construction
    (``tests/test_transect_walk.py``).

    What stays HERE is this reader's own forgiveness: the quantization
    allowance (``_pair_quant_noise_m`` on the crossed way — the two hits
    are ring vertices interpolated along ring edges, the identical
    emit/weld envelope; without it a 0.1 m weld quantum across a 23 m
    taxiway reads as 0.43 % of phantom transverse grade) and the declared
    apron-terrace step.  The BUDGET is the shared law function.

    ``stations_out`` (optional list) receives every walked station, so a
    caller can join the priced population to the sidecar's bound spans
    (the ``priced / bound / unbound`` line) without walking twice."""
    if not taxi_axes:
        return [], 0, 0, 0
    if _TW is None:                                    # pragma: no cover
        return [], 0, 0, 0
    by_key: Dict[object, "Way"] = {}
    tshapes: List = []
    for w in ways:
        if w.role not in _TRANSVERSE_ROLES:
            continue
        nn = (w.nids[:-1] if len(w.nids) > 1 and w.nids[0] == w.nids[-1]
              else w.nids)
        ring = []
        for k, nid in enumerate(nn):
            if nid not in nodes or k >= len(w.elevs) or w.elevs[k] is None:
                ring = []
                break
            x, y = ll_to_m(*nodes[nid])
            ring.append((x, y, float(w.elevs[k])))
        if len(ring) >= 3:
            key = (str(w.wid), len(tshapes))
            by_key[key] = w
            tshapes.append(_TW.TransectShape(role=w.role, ring=ring,
                                             key=key))
    if not tshapes:
        return [], 0, 0, 0
    taxes = []
    for entry in taxi_axes:
        taxes.append(_TW.TransectAxis(
            poly=entry[0], seg_caps=entry[1],
            is_service=bool(entry[4]) if len(entry) > 4 else False))

    # A TRUCK ROUTE IS NOT AN AIRCRAFT SPINE (cycle 9; lockstep with
    # ``grade_graph._reads_service_spines``).  A service axis may only
    # censure the road family's own shapes — otherwise a road passing an
    # apron stamps the apron with a cross-section it has no spine for
    # (measured: ``transverse::apron|apron`` +176 at HECA 10 000 when the
    # road feed joined the graph).  The scope is the LATERAL PASS'S OWN
    # target roles, so priced ⟺ planted in BOTH directions.
    def _priced_roles(axis):
        return (_TRANSVERSE_SERVICE_ROLES if axis.is_service
                else _TRANSVERSE_TAXI_ROLES)

    out: List[Violation] = []
    n_rows = 0
    hit_shapes: set = set()
    counted: list = []
    for st in _TW.walk_transects(tshapes, taxes, _priced_roles,
                                 station_count=counted):
        way = by_key[st.shape_key]
        n_rows += 1
        hit_shapes.add(way.wid)
        if stations_out is not None:
            stations_out.append(st)
        width = st.width_m
        dz = st.dz
        # THE ONE LAW FUNCTION, BOTH READERS (spec step 1) — plus this
        # reader's own encoding envelope.
        allow = (_transverse_span_budget(st.cap_l, width)
                 + _pair_quant_noise_m(way))
        # APRON TERRACE LOCKSTEP.  A cross-section whose two hits sit on
        # OPPOSITE sides of a declared joint has a DECLARED step between
        # them — the same fact the within-pair reader already forgives,
        # read by a different instrument.  Leaving it out left the
        # transverse check as the last joint-blind reader: KCLT and HEAZ
        # each returned cross-sections whose own |dz| was BELOW the
        # declared step of the joint they span, reported as defects.  One
        # declared population, one number, every reader.
        if terrace_joints_m:
            pa, pb = st.point_lo(), st.point_hi()
            allow += _terrace_step_allowance(terrace_joints_m,
                                             pa[0], pa[1], pb[0], pb[1])
        if dz <= allow:
            continue
        pa, pb = st.point_lo(), st.point_hi()
        out.append(Violation(
            grade_pct=100.0 * dz / width,
            excess_pct=100.0 * (dz - allow) / width,
            distance_m=width, de_m=dz,
            way_a=way, way_b=way,
            pt_a=pa, pt_b=pb,
            elev_a=st.z_lo, elev_b=st.z_hi))
    out.sort(key=lambda v: -v.grade_pct)
    n_stations = counted[0] if counted else 0
    return out, n_stations, n_rows, len(hit_shapes)



def _check_strip_seam_tears(
    vertices: List[Vertex],
    ways: List[Way],
    node_ll: Optional[Dict[str, Tuple[float, float]]] = None,
    radius_m: float = STRIP_SEAM_TEAR_RADIUS_M,
    min_step_m: float = STRIP_SEAM_TEAR_MIN_STEP_M,
    min_distance_m: float = STRIP_SEAM_TEAR_MIN_DISTANCE_M,
    open_boundary_floor_m: float = STRIP_SEAM_OPEN_BOUNDARY_FLOOR_M,
    declared_walls: "Optional[DeclaredWallSteps]" = None,
) -> List[Violation]:
    """DEM-free SEAM-tear sentinel BETWEEN two different ``graded_strip``
    shapes — the cross-shape twin of ``_check_adjacent_ground_edges``.

    A single strip drapes terrain and carries no lawful grade cap, so a
    steep edge WITHIN one strip is not provably wrong DEM-free.  But two
    distinct strips that meet along a seam must AGREE in elevation where
    their nodes fall near-adjacent: a metre-plus altitude step across a
    sub-``radius_m`` gap is a clip / weld discontinuity (the in-sim "sharp
    cliff"), which no lawful terrain drape produces (real terracing steps
    between neighbouring strips stay ~0.3 m — see the module constants).

    A pair qualifies when the two nodes belong to DIFFERENT strip ways
    (same-way pairs are the within-shape check's business), their planar
    distance is under ``radius_m``, their absolute altitude difference is
    over ``min_step_m``, AND the implied grade exceeds
    ``STRIP_SEAM_TEAR_MIN_GRADE`` (steep-relief airports hold lawful
    metre-plus deltas between strips several metres apart — hillside
    drape — while true seam cliffs run far past 50 %; an exactly-interned
    shared node carries one value, so a same-coordinate pair with a real
    delta is a stacked bare WALL and is flagged).  Ways that carry the same
    ``shapeID`` are treated as one shape (a strip emitted as several ways)
    and skipped.

    WALL-SPANNED EXEMPTION (no-stacked-nodes unit, 2026-07-19): a level
    change between two strips rendered as DELIBERATE wall geometry — a
    ``retaining_wall`` way referencing BOTH endpoints (its top row welds
    the upper strip's chain, its bottom row the retreated lower strip)
    — is the ruling's sanctioned form, not a bare tear; the face fills
    the gap the bare-seam reading assumes empty.

    STRADDLE form (HECA, 2026-08-01): the same sanctioned face also sits
    BETWEEN two nodes neither of which the wall references — a pavement
    weld vertex metres up-slope paired against the wall's own bottom row.
    A pair is straddle-exempt when a ``retaining_wall`` segment crosses
    the pair's INTERIOR (within ``STRIP_SEAM_WALL_STRADDLE_TOL_M``, the
    contact point off both endpoints), that wall way's elevation range
    brackets both pair altitudes to within one step floor, AND ungraded
    ground lies between the two nodes — the pair's connecting segment
    must leave the graded domain (``STRIP_SEAM_GRADED_ROLES`` polygons)
    by more than ``STRIP_SEAM_OPEN_GROUND_MIN_M``.  That last clause is
    the owner's law: the exemption is for the graded→DEM terrace in OPEN
    ground, so a tear INTERIOR to graded ground (corridor zones 1-2, or a
    filled pocket) is never dissolved by a wall face that happens to
    cross it.

    OPEN-BOUNDARY FLOOR (PROVISIONAL, owner 2026-08-01): that same
    open-ground test now also sets the pair's STEP FLOOR.  A pair with
    ungraded ground in its interior sits at the graded→DEM boundary and
    is reported only past ``open_boundary_floor_m``
    (``STRIP_SEAM_OPEN_BOUNDARY_FLOOR_M``, 15 m) — the owner is judging
    unwalled terraces in the simulator and raised the floor until then.
    A pair whose interior stays graded keeps ``min_step_m`` (1 m).  The
    wall exemptions above are unchanged and still run for pairs that
    clear the floor.

    DECLARED WALL STEP (owner RULINGS 2026-10-15b): a pair across a
    declared ``wall_terrace`` line (``declared_walls``) is the wall's own
    riser read again, forgiven up to its declared step
    (:class:`DeclaredWallSteps`); ``None`` judges as before.

    Runs in ~linear time via a spatial grid over the strip nodes (never an
    O(n^2) all-pairs scan — airports reach ~50k strip nodes).  Returns
    ``Violation`` rows (``grade_pct`` = the seam's near-vertical grade),
    worst-step first."""
    # Restrict to strip vertices carrying a known elevation, keeping a map
    # back to the global vertex index only for readability of intent.
    strip_vertices: List[Vertex] = [
        v for v in vertices
        if v.elev is not None
        and ways[v.way_idx].tags.get("role") == STRIP_SEAM_ROLE
    ]
    if len(strip_vertices) < 2:
        return []
    # Wall-vertex registry for the wall-spanned exemption: coordinate
    # key -> set of retaining_wall way indices referencing it.  Wall
    # rows are emitted at the exact canonical coordinates of the chains
    # they weld, so exact (cm-rounded) matching suffices.
    wall_keys: Dict[Tuple[int, int], set] = defaultdict(set)
    for v in vertices:
        if ways[v.way_idx].tags.get("role") == "retaining_wall":
            wall_keys[(round(v.x * 100), round(v.y * 100))].add(v.way_idx)

    def _wall_spans(a: Vertex, b: Vertex) -> bool:
        wa = wall_keys.get((round(a.x * 100), round(a.y * 100)))
        if not wa:
            return False
        wb = wall_keys.get((round(b.x * 100), round(b.y * 100)))
        return bool(wb) and bool(wa & wb)

    cell = max(radius_m, 0.5)

    # Straddle exemption: the wall's own FACE segments, plus the per-way
    # elevation range the face spans.  Wall vertices arrive in ring order
    # per way, so consecutive same-way entries are the face's segments.
    #
    # RING-CLOSING FACE (2026-08-01): ``_build_vertex_edge_tables`` drops
    # a closed ring's repeated last node, so walking the vertex table
    # alone MISSES each wall ring's closing segment — its end cap, a real
    # emitted face.  Close every wall ring here, exactly as that function
    # closes every ring for its EDGE table.  (Measured: production walls
    # are 100 % closed rings — 95/95 across the four battery patches.)
    wall_segs: List[Tuple[float, float, float, float, int]] = []
    wall_elev_range: Dict[int, Tuple[float, float]] = {}
    if wall_keys:
        wall_pts: Dict[int, List[Tuple[float, float]]] = defaultdict(list)
        for v in vertices:
            if ways[v.way_idx].tags.get("role") != "retaining_wall":
                continue
            wall_pts[v.way_idx].append((v.x, v.y))
            if v.elev is not None:
                lo, hi = wall_elev_range.get(
                    v.way_idx, (v.elev, v.elev))
                wall_elev_range[v.way_idx] = (
                    min(lo, v.elev), max(hi, v.elev))
        for w_idx, pts in wall_pts.items():
            for k in range(len(pts) - 1):
                wall_segs.append((pts[k][0], pts[k][1],
                                  pts[k + 1][0], pts[k + 1][1], w_idx))
            if len(pts) > 2 and pts[-1] != pts[0]:
                wall_segs.append((pts[-1][0], pts[-1][1],
                                  pts[0][0], pts[0][1], w_idx))
    # The wall-face index and the straddle predicate now live in the ONE
    # strip-seam law module (spec seam-continuity-v2 §1) — same grid, same
    # cell, same tolerance; imported, never re-derived.
    wall_faces = _WallFaces(wall_segs, wall_elev_range, cell)

    # The graded domain, for the open-ground clause.  Ring points come
    # from the vertex table (closing repeat already dropped), so each
    # entry is the way's ring in order.
    #
    # BUILT UNCONDITIONALLY since the open-boundary floor (2026-08-01).
    # Under the straddle-only v2 the domain was reachable only from
    # ``_wall_straddles`` and was built under ``if wall_keys``; the floor
    # gates EVERY pair, and an empty domain answers "not covered" to every
    # query — which would read every pair as open boundary and silence a
    # wall-free patch's tears wholesale.  The guard is not an optimisation
    # to restore.
    _graded_ring_pts: Dict[int, List[Tuple[float, float]]] = defaultdict(list)
    for v in vertices:
        if ways[v.way_idx].tags.get("role") in STRIP_SEAM_GRADED_ROLES:
            _graded_ring_pts[v.way_idx].append((v.x, v.y))
    graded_domain = _GradedDomain(
        [pts for pts in _graded_ring_pts.values() if len(pts) >= 3],
        STRIP_SEAM_OPEN_GROUND_MIN_M)

    def _open_ground_between(a: Vertex, b: Vertex) -> bool:
        """Does UNGRADED ground lie between the two nodes?  The shared
        law's predicate (``strip_seam_law.open_ground_between``), bound to
        this instrument's vertex type."""
        return _open_ground_between_law(graded_domain, a.x, a.y, b.x, b.y)

    def _wall_straddles(a: Vertex, b: Vertex, open_ground: bool) -> bool:
        """The shared law's STRADDLE predicate
        (``strip_seam_law.WallFaces.straddles``), bound to this
        instrument's vertex type and step floors."""
        return wall_faces.straddles(
            a.x, a.y, a.elev, b.x, b.y, b.elev,
            open_ground=open_ground, min_step_m=min_step_m,
            min_distance_m=min_distance_m)

    grid = _bucket_vertices(strip_vertices, cell)
    out: List[Violation] = []
    for v_local, v in enumerate(strip_vertices):
        cx = int(math.floor(v.x / cell))
        cy = int(math.floor(v.y / cell))
        for dcx in (-1, 0, 1):
            for dcy in (-1, 0, 1):
                bucket = grid.get((cx + dcx, cy + dcy))
                if not bucket:
                    continue
                for u_local in bucket:
                    if u_local <= v_local:
                        continue  # each unordered pair considered once
                    u = strip_vertices[u_local]
                    if u.way_idx == v.way_idx:
                        continue  # same strip — within-shape check owns it
                    way_v = ways[v.way_idx]
                    way_u = ways[u.way_idx]
                    shape_v = way_v.tags.get("shapeID")
                    shape_u = way_u.tags.get("shapeID")
                    if shape_v is not None and shape_v == shape_u:
                        continue  # one strip emitted as several ways
                    d = math.hypot(v.x - u.x, v.y - u.y)
                    if d >= radius_m:
                        continue  # too far apart to be a seam
                    de = abs(v.elev - u.elev)
                    # THE PAIR PREDICATE — one arithmetic, shared with the
                    # healer's guard allowance (v4 §1,
                    # ``strip_seam_law.seam_pair_is_tear`` /
                    # ``seam_guard_allowance_m``).  Value-identical to the
                    # two inline conjuncts it replaces.
                    if not _seam_pair_is_tear(
                            de, d, min_step_m=min_step_m,
                            min_grade=STRIP_SEAM_TEAR_MIN_GRADE,
                            min_distance_m=min_distance_m):
                        continue  # lawful terrace step / noise, or a
                        # steep-terrain drape rather than a cliff
                    grade = de / max(d, min_distance_m)
                    if _wall_spans(v, u):
                        continue  # deliberate retaining_wall face
                    if (declared_walls is not None and de <= declared_walls
                            .allowance(v.x, v.y, u.x, u.y)):
                        continue  # the declared wall's riser (15b)
                    # The open-ground test is now BOTH the straddle
                    # exemption's precondition and the pair's step-floor
                    # selector, so compute it once.
                    open_ground = _open_ground_between(v, u)
                    if open_ground and de <= open_boundary_floor_m:
                        continue  # graded→DEM terrace, under the
                        # PROVISIONAL open-boundary floor (owner
                        # 2026-08-01, pending in-sim review)
                    if _wall_straddles(v, u, open_ground):
                        continue  # face crosses BETWEEN the two nodes,
                        # and ungraded ground lies between them
                    row = Violation(
                        grade_pct=grade * 100,
                        excess_pct=grade * 100,
                        distance_m=d,
                        de_m=de,
                        way_a=way_v, way_b=way_u,
                        pt_a=(v.x, v.y), pt_b=(u.x, u.y),
                        elev_a=v.elev, elev_b=u.elev)
                    # THE ROW CARRIES THE PAIR MIDPOINT (spec §32 (3);
                    # RULINGS 2026-09-12ag): a seam tear is a PAIR of
                    # nodes, so its site is the midpoint between them,
                    # exactly as ``_check_airside_no_step`` reports its
                    # own pair.  Without it ``run_checks`` falls back to
                    # the offending way's RING CENTROID, which at LEMD
                    # named a point 220 m from the 8.27 m tear and sent
                    # the cockpit block's first find to empty ground.
                    if node_ll is not None:
                        a_ll = node_ll.get(v.nid)
                        b_ll = node_ll.get(u.nid)
                        if a_ll is not None and b_ll is not None:
                            row.lat = 0.5 * (float(a_ll[0]) + float(b_ll[0]))
                            row.lon = 0.5 * (float(a_ll[1]) + float(b_ll[1]))
                    out.append(row)
    out.sort(key=lambda v: -v.de_m)
    return out


# ── Stacked-node invariant ──────────────────────────────────────
# OWNER RULING 2026-07-19: nodes can NEVER be stacked — two distinct
# OSM node ids at the same coordinate are illegal regardless of their
# elevations ("if they are in the same spot they must be merged and
# share the same elevation").  A genuine level change must be emitted
# as HORIZONTAL wall geometry (two node columns offset in plan — the
# retaining_wall machinery), never as coincident nodes with different
# elevations (those render as bare near-vertical mesh tears: the CYXY
# d=0.00 audit pairs, the SPLP seam site).  Cap is ZERO.
#
# The emitter's canonical-point registry spaces distinct points by its
# 0.5 m proximity tolerance, and stacked twins are emitted at the
# IDENTICAL canonical lat/lon — so anything under this radius is "the
# same spot" with wide margin, not a near-adjacent pair (those belong
# to the proximity / seam checks).
STACKED_NODE_XY_TOL_M = 0.05
# Two nodes at one spot violate the invariant when their ELEVATIONS
# differ — "they must be merged and share the same elevation".  A
# same-value coordinate twin is a legal OSM-encoding artifact (an OSM
# ring cannot reference one node id twice, so a figure-8 revisit emits
# a twin carrying identical claims; the mesh welds by coordinates into
# ONE vertex with one elevation — no tear exists).  Emitted altitudes
# are rounded to 0.1 m, so anything above this noise floor is a real
# disagreement.
STACKED_NODE_ALT_TOL_M = 0.05


def _check_stacked_nodes(
    vertices: List[Vertex],
    ways: List[Way],
    xy_tol_m: float = STACKED_NODE_XY_TOL_M,
    alt_tol_m: float = STACKED_NODE_ALT_TOL_M,
) -> List[Violation]:
    """STRUCTURAL stacked-node detector (owner invariant 2026-07-19).

    Flags every pair of DISTINCT node ids lying within ``xy_tol_m`` of
    each other whose claimed elevations disagree by more than
    ``alt_tol_m`` — one Violation row per node pair.  Same-value
    coordinate twins (the figure-8 OSM-encoding artifact) and
    elevation-less pairs (both drape onto the DEM — one surface) are
    NOT violations: the invariant is about the rendered surface, and
    those weld into one mesh vertex.  Works identically on test-DEM
    and production-DEM builds: the invariant is structural, so it
    needs no per-airport calibration and no DEM.

    Linear-time via the shared spatial grid; never an all-pairs scan.
    """
    # One entry per node id: representative coordinate, every elevation
    # claimed for it across referencing ways, a representative way.
    by_nid: Dict[str, list] = {}
    for v in vertices:
        entry = by_nid.get(v.nid)
        if entry is None:
            by_nid[v.nid] = [v.x, v.y, [] if v.elev is None else [v.elev],
                             v.way_idx]
        elif v.elev is not None:
            entry[2].append(v.elev)
    entries = [(nid, e[0], e[1], e[2], e[3])
               for nid, e in by_nid.items()]
    if len(entries) < 2:
        return []
    cell = 0.5
    grid: Dict[Tuple[int, int], List[int]] = defaultdict(list)
    for i, (_nid, x, y, _elevs, _w) in enumerate(entries):
        grid[(int(math.floor(x / cell)), int(math.floor(y / cell)))].append(i)
    out: List[Violation] = []
    for i, (nid_a, xa, ya, elevs_a, way_a) in enumerate(entries):
        cx = int(math.floor(xa / cell))
        cy = int(math.floor(ya / cell))
        for dcx in (-1, 0, 1):
            for dcy in (-1, 0, 1):
                for j in grid.get((cx + dcx, cy + dcy), ()):
                    if j <= i:
                        continue  # each unordered pair once
                    (nid_b, xb, yb, elevs_b, way_b) = entries[j]
                    d = math.hypot(xa - xb, ya - yb)
                    if d > xy_tol_m:
                        continue
                    if not elevs_a or not elevs_b:
                        continue  # both drape the DEM — one surface
                    elev_a = sum(elevs_a) / len(elevs_a)
                    elev_b = sum(elevs_b) / len(elevs_b)
                    de = abs(elev_a - elev_b)
                    if de <= alt_tol_m:
                        continue  # same-value encoding twin — merged in mesh
                    grade = de / max(d, 0.01)
                    out.append(Violation(
                        grade_pct=grade * 100,
                        excess_pct=grade * 100,
                        distance_m=d,
                        de_m=de,
                        way_a=ways[way_a], way_b=ways[way_b],
                        pt_a=(xa, ya), pt_b=(xb, yb),
                        elev_a=elev_a, elev_b=elev_b))
    out.sort(key=lambda v: -v.de_m)
    return out


# ── THE SENTINEL FLOOR — a graded vertex far below its own ground band
# (RULINGS 2026-09-13, lane ``v2zerocrater``) ────────────────────────

#: How far under the patch's OWN ground band a vertex must sit before it is
#: read as a SENTINEL rather than as geometry — THE LAW'S OWN NUMBER
#: (``emit.toml [cockpit] sentinel_drop_m``, resolved through
#: :func:`sentinel_drop_m`), never a literal typed here.  The design
#: surface's whole vertical range at a real airport is a few tens of metres
#: (KCLT: 202-226 m over 4 km); a value this far below the patch's robust
#: floor is not a cut, it is a no-data / homogeneous-block 0.0 leaking into
#: the product.  The fallback applies only where the law tables cannot be
#: imported at all (a bare-tree probe).
_SENTINEL_DROP_FALLBACK_M: float = 50.0


def sentinel_drop_m() -> float:
    """``emit.toml [cockpit] sentinel_drop_m`` — the sentinel floor's drop."""
    try:
        from auto_patch_v2.law import tables as _T
        return float(_T.cockpit(_T.load_default()).sentinel_drop_m)
    except Exception:
        return _SENTINEL_DROP_FALLBACK_M

#: The robust floor the drop is measured from — the patch's 5th-percentile
#: emitted elevation, never its MINIMUM (the crater IS the minimum, so a
#: minimum-based floor can never see it).
SENTINEL_FLOOR_PCTL: float = 5.0

#: Below this many valued nodes a percentile is not a ground band at all
#: (a fixture, a one-ring probe patch): the family reports nothing.
SENTINEL_MIN_NODES: int = 20


def _check_sentinel_elevation(ways: List[Way], nodes,
                              ground_envelope=None) -> List[Violation]:
    """SENTINEL ELEVATION: an emitted vertex more than ``sentinel_drop_m()``
    outside the ground band — BOTH sides (issue #623).

    THE CLASS (RULINGS 2026-09-13m, lane ``v2zerocrater``): KCLT shipped 20
    apron vertices at exactly z = 0.00 over 217 m ground — a 90 x 65 m mesh
    pit to sea level with a 130 m skirt — because that piece of the design
    sheet reached the least-squares solve carrying only homogeneous rows,
    whose minimiser is 0.  ITS MIRROR (issue #623): CZNL shipped 15 strip
    vertices at exactly 1,798.00 m beside a 535 m runway, a lake's level
    read off the mountainside at the tile edge, and the floor-only family
    said nothing.  The engine now refuses to emit either (``solve/design``
    §9c; ``solve/ground_band``); this is the SHIP-SIDE net.

    THE BAND: the sidecar's ``ground_envelope`` (``[lowest, highest]``
    lawful elevation — the hull of the DEM under the whole map, widened by
    the drop) when the patch carries it; a patch that predates the key is
    read patch-intrinsically against a ROBUST band — the drop below its own
    5th percentile, the drop above its 95th — never the extremes, which ARE
    the defect.  The twin of ``auto_patch_v2.verify.pins.sentinel_elevation``.

    One row per offending node, ``de_m`` = how far beyond the band's
    reference level it sits.
    """
    vals: List[Tuple[str, float, int, int]] = []
    for wi, w in enumerate(ways):
        for k, (nid, e) in enumerate(zip(w.nids, w.elevs)):
            if e is not None:
                vals.append((nid, float(e), wi, k))
    drop_m = sentinel_drop_m()
    # one node, one row: its lowest and its highest value (they differ only
    # on a stacked identity, which ``stacked_nodes`` names)
    lows: Dict[str, Tuple[float, int]] = {}
    highs: Dict[str, Tuple[float, int]] = {}
    for nid, e, wi, _k in vals:
        if nid not in lows or e < lows[nid][0]:
            lows[nid] = (e, wi)
        if nid not in highs or e > highs[nid][0]:
            highs[nid] = (e, wi)
    if ground_envelope:
        floor, ceiling = float(ground_envelope[0]), float(ground_envelope[1])
        ref_lo, ref_hi = floor + drop_m, ceiling - drop_m
    else:
        if len(vals) < SENTINEL_MIN_NODES:
            return []
        zs = sorted(e for e, _w in lows.values())

        def _at(pctl: float) -> float:
            return zs[max(0, min(len(zs) - 1,
                                 int(round((pctl / 100.0) * (len(zs) - 1)))))]
        ref_lo, ref_hi = _at(SENTINEL_FLOOR_PCTL), _at(100.0 - SENTINEL_FLOOR_PCTL)
        floor, ceiling = ref_lo - drop_m, ref_hi + drop_m
    out: List[Violation] = []
    for nid, (e, wi) in lows.items():
        if e >= floor:
            e, wi = highs[nid]
            if e <= ceiling:
                continue
        ref = ref_lo if e < floor else ref_hi
        ll = nodes.get(nid)
        w = ways[wi]
        v = Violation(
            grade_pct=0.0, excess_pct=0.0, distance_m=0.0,
            de_m=float(abs(ref - e)), way_a=w, way_b=w,
            pt_a=(0.0, 0.0), pt_b=(0.0, 0.0), elev_a=float(e),
            elev_b=float(ref))
        if ll is not None:
            v.lat, v.lon = float(ll[0]), float(ll[1])
        out.append(v)
    out.sort(key=lambda r: -r.de_m)
    return out


# ── APRON TERRACE LAW — the validator twin (owner ruling 2026-08-04;
# spec ``docs/specs/apron-terrace-law-spec.md`` §5) ──────────────────
# The emitter half is
# ``elevation_per_surface.route_profile.apron_terrace``; the joints
# themselves arrive through the ``terrace_joints`` sidecar key, so both
# readers judge the IDENTICAL declared population — a re-derivation here
# would be a second instrument over the same ground, which is the failure
# mode this campaign keeps paying for.
#
# The BINDING CONSTRAINT (joints never cross a taxi spine/route) is
# STRUCTURAL in the emitter: a joint is born as the terrace line MINUS the
# corridor cover.  These checks are its twin — visibility, not
# enforcement.  A hit here means the structural guarantee was broken and
# the round STOPS.


# Synthetic ways so a terrace-joint finding prints and geocodes through
# the ordinary ``Violation`` path (``_label`` / ``_way_latlon`` read a Way;
# a bare ``None`` would crash the reporter on the ONE class that must
# always be heard).
_TERRACE_JOINT_WAY = Way("terrace_joint", "retaining_wall",
                         "apron_terrace_joint", "", [], [], {})
_TERRACE_ROUTE_WAY = Way("taxi_route", "taxiway_route", "routes_exact",
                         "", [], [], {})
_TERRACE_STRIP_WAY = Way("runway_strip", "runway", "strip_footprint",
                         "", [], [], {})


def _segments_cross(p, q, r, s) -> bool:
    """Proper/improper segment intersection test in the metre frame."""
    def _o(a, b, c):
        return ((b[0] - a[0]) * (c[1] - a[1])
                - (b[1] - a[1]) * (c[0] - a[0]))

    d1, d2 = _o(r, s, p), _o(r, s, q)
    d3, d4 = _o(p, q, r), _o(p, q, s)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)):
        return True

    def _on(a, b, c):
        return (abs(_o(a, b, c)) <= 1e-9
                and min(a[0], b[0]) - 1e-9 <= c[0] <= max(a[0], b[0]) + 1e-9
                and min(a[1], b[1]) - 1e-9 <= c[1] <= max(a[1], b[1]) + 1e-9)

    return (_on(r, s, p) or _on(r, s, q) or _on(p, q, r) or _on(p, q, s))


def _terrace_joints_to_m(terrace_joints_ll, ll_to_m):
    """Sidecar rows → ``[(points_m, step_m), …]`` in the audit frame; a
    pack wall's step is :func:`_declared_joint_step`'s."""
    out = []
    for row in (terrace_joints_ll or []):
        pts = row.get("points") or []
        if len(pts) < 2:
            continue
        out.append(([ll_to_m(float(la), float(lo)) for (la, lo) in pts],
                    _declared_joint_step(row)))
    return out


#: the patch writes elevations to the centimetre — the rounding the
#: emitter adds to a retaining wall's declared height
#: (``pipeline/publication._EMIT_Z_ROUND_M``, quoted, never imported)
_WALL_EMIT_ROUND_M = 0.01


def _declared_joint_step(row) -> float:
    """The step a declared joint forgives.  A PACK WALL (``wall_terrace``,
    not a walled tunnel mouth) declares its OWN HEIGHT along its whole
    outline (owner RULINGS 2026-10-19ao, #507: "a declared pack wall may
    bound an airside apron step at its own height ... declared at wall
    height in the census only") — never the emitter's ``step_m``, which
    reads the step at the wall's lot pairings only (one pairing at HECA's
    ``metal_strip_2.obj`` comp12: 1.60 m declared under a 3.10 m wall).
    The census-only reading: the sidecar and the geometry are unchanged.
    Every other joint declares its sidecar ``step_m``."""
    step = float(row.get("step_m") or 0.0)
    if row.get("kind") != WALL_TERRACE_JOINT_KIND or _is_mouth_wall_joint(row):
        return step
    h = row.get("height_m")
    if h is None:
        return step
    return max(step, round(float(h) + _WALL_EMIT_ROUND_M, 4))


#: ``kind`` of a declared joint that is a below-grade TRENCH WALL, not a
#: surface terrace (the basin emitter's own literal, quoted here because
#: a validator must not import solver state).
BASIN_WALL_JOINT_KIND = "basin_trench_wall"

#: ``kind`` of a declared WALL terrace (``pipeline/publication.
#: wall_terrace_joints``; RULINGS 2026-10-03c "the wall is the step") —
#: the emitter's literal, quoted, never imported.
WALL_TERRACE_JOINT_KIND = "wall_terrace"
#: the shape-label suffix of a walled tunnel MOUTH's wall terrace — the
#: emitter's ``f"{path}#mouth"`` in ``airport/road_ramp.mouth_wall_pieces``
#: (pinned by ``tests/test_mouth_census.py``).
MOUTH_WALL_LABEL_SUFFIX = "#mouth"


def _is_mouth_wall_joint(row) -> bool:
    """A declared walled tunnel-MOUTH joint (RULINGS 2026-10-15a (1)(2)):
    a ``wall_terrace`` record whose shape is a mouth piece."""
    if row.get("kind") != WALL_TERRACE_JOINT_KIND:
        return False
    return any(str(s).endswith(MOUTH_WALL_LABEL_SUFFIX)
               for s in (row.get("shapes") or ()))


#: the shape label of the band's declared wall against an in-band road at
#: their shared kerb — ``pipeline/band_road_wall.LABEL``, quoted, never
#: imported (owner RULINGS 2026-10-19a / 19i, #951)
BAND_ROAD_WALL_LABEL = "band_road_wall"


def _is_band_road_wall_joint(row) -> bool:
    """A declared band-to-road wall (RULINGS 2026-10-19i): a
    ``wall_terrace`` record whose shape is :data:`BAND_ROAD_WALL_LABEL`."""
    return (row.get("kind") == WALL_TERRACE_JOINT_KIND
            and BAND_ROAD_WALL_LABEL in (row.get("shapes") or ()))


def _band_road_walls_forgive(rows, terrace_joints_ll, ll_to_m) -> list:
    """``rows`` less each pair whose chord crosses a declared band-road wall
    (:data:`BAND_ROAD_WALL_LABEL`) and whose step that wall's declared step
    covers: the runway-end profile reads the ground beyond a runway end,
    and the band's wall against a road inside it is lawful there (owner
    RULINGS 2026-10-19i; #951 round 7, KLAX 33.947324, -118.436533: a
    1.86 m riser over 3.47 m read as a -53 % end-profile pair)."""
    walls = [r for r in (terrace_joints_ll or []) if _is_band_road_wall_joint(r)]
    if not walls or not rows:
        return rows
    declared = DeclaredWallSteps(walls, ll_to_m)
    return [v for v in rows
            if v.de_m > declared.allowance(v.pt_a[0], v.pt_a[1], v.pt_b[0], v.pt_b[1])]


def _terrace_joint_strip_exempt(terrace_joints_ll) -> list:
    """Per JOINT (index-aligned with :func:`_terrace_joints_to_m`): is it a
    wall the owner ruled lawful INSIDE a safety-area band?  The band's wall
    against a road below it (19a / 19i: "the band's edge against the road
    is a stand-off plus retaining wall") stands in the strip by law, so
    ``terrace_joint_strip`` (2026-08-01, walls at a runway's edge) does not
    read it."""
    # owner RULINGS 2026-10-27t (#1201): and the wall at a runway-end walled
    # plate (the emitter's ``walled_plate`` flag) is lawful at the safety
    # area's end
    return [_is_band_road_wall_joint(r) or bool(r.get("walled_plate"))
            for r in (terrace_joints_ll or [])
            if len(r.get("points") or []) >= 2]


def _terrace_joint_carried_flags(terrace_joints_ll) -> list:
    """Per JOINT, per POINT: is this stretch of the declared step inside
    a below-grade region a pad/shell CARRIES? (spec
    ``docs/specs/lemd-rim-and-stations-spec.md`` Amendment 3.)

    Index-aligned with :func:`_terrace_joints_to_m`'s output — a row the
    emitter published no flags for reads all-False, so every apron
    terrace joint and every patch built before the amendment is judged
    exactly as before.  The flags are the EMITTER's, off the yield
    population's own geometry; nothing here re-derives "carried".

    A declared walled tunnel MOUTH (:func:`_is_mouth_wall_joint`) is
    carried along its whole run (owner RULINGS 2026-10-15b, census option
    1): the deck carries the ground over the portal, so the mouth is the
    Amendment-3 case and not a wall at the runway edge (2026-08-01).
    """
    out = []
    for row in (terrace_joints_ll or []):
        pts = row.get("points") or []
        if len(pts) < 2:
            continue
        if _is_mouth_wall_joint(row):
            out.append([True] * len(pts))
            continue
        flags = row.get("carried")
        if (row.get("kind") != BASIN_WALL_JOINT_KIND
                or not isinstance(flags, list)
                or len(flags) != len(pts)):
            out.append([False] * len(pts))
            continue
        out.append([bool(v) for v in flags])
    return out


def _joint_segment_carried(carried_flags, joint_index: int,
                           segment_index: int) -> bool:
    """Is the crossed SEGMENT carried?  Both of its endpoints must be —
    a wall running off the shell onto open ground severs the route at
    exactly the point it leaves, and that severance is real."""
    if not carried_flags or joint_index >= len(carried_flags):
        return False
    flags = carried_flags[joint_index]
    if segment_index + 1 >= len(flags):
        return False
    return bool(flags[segment_index]) and bool(flags[segment_index + 1])


class _JointSegments:
    """Every declared joint's segments with their bounding boxes — the
    CANDIDATE FILTER of :func:`_terrace_step_allowance`.  A chord can cross
    (or touch, ``_segments_cross``'s 1e-9 envelope) only a segment whose
    box meets its own, so the exact predicate runs on those alone.  Built
    once per joint list: a cut gap piece (spec §55) brings ~180 joints /
    ~3,100 segments under shapes of thousands of vertices, and the plain
    joint x segment walk per pair did not finish (MEASURED at HECA: no
    census output in 30 min)."""

    #: metres: wider than ``_segments_cross``'s own touching envelope
    PAD_M = 1e-6

    def __init__(self, joints) -> None:
        import numpy as np
        seg = [(j, k, pts[k], pts[k + 1]) for j, (pts, _step) in enumerate(joints)
               for k in range(len(pts) - 1)]
        self.joints = joints
        self.seg = [(j, a, b) for j, _k, a, b in seg]
        ax = np.array([[a[0], a[1], b[0], b[1]] for _j, _k, a, b in seg],
                      dtype=float).reshape(-1, 4)
        self.x_lo = np.minimum(ax[:, 0], ax[:, 2]) - self.PAD_M
        self.x_hi = np.maximum(ax[:, 0], ax[:, 2]) + self.PAD_M
        self.y_lo = np.minimum(ax[:, 1], ax[:, 3]) - self.PAD_M
        self.y_hi = np.maximum(ax[:, 1], ax[:, 3]) + self.PAD_M

    def crossed(self, p, q) -> list:
        """The joints the chord ``p``-``q`` crosses, ascending, each once."""
        near = ((self.x_lo <= max(p[0], q[0])) & (self.x_hi >= min(p[0], q[0]))
                & (self.y_lo <= max(p[1], q[1])) & (self.y_hi >= min(p[1], q[1])))
        hit: list = []
        for i in near.nonzero()[0].tolist():
            j, a, b = self.seg[i]
            if (not hit or hit[-1] != j) and _segments_cross(p, q, a, b):
                hit.append(j)
        return hit

    def touched(self, p, tol_m: float) -> list:
        """The joints with a segment within ``tol_m`` of the point ``p``,
        ascending, each once."""
        near = ((self.x_lo - tol_m <= p[0]) & (self.x_hi + tol_m >= p[0])
                & (self.y_lo - tol_m <= p[1]) & (self.y_hi + tol_m >= p[1]))
        hit: list = []
        for i in near.nonzero()[0].tolist():
            j, a, b = self.seg[i]
            if (not hit or hit[-1] != j) and _point_segment_m(p, a, b) <= tol_m:
                hit.append(j)
        return hit


def _point_segment_m(p, a, b) -> float:
    """The distance from ``p`` to the segment ``a``-``b`` (metres)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    n2 = dx * dx + dy * dy
    u = 0.0 if n2 <= 0.0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n2))
    return math.hypot(p[0] - a[0] - u * dx, p[1] - a[1] - u * dy)


#: the one joint list a census run prices (identity-keyed, as
#: ``auto_patch_v2.verify.steps._INDEX`` is)
_JOINT_SEGMENTS: dict = {}


def _terrace_step_allowance(terrace_joints_m, xa, ya, xb, yb) -> float:
    """Σ of the declared step heights of every joint this chord crosses."""
    cached = _JOINT_SEGMENTS.get("index")
    if cached is None or cached.joints is not terrace_joints_m:
        cached = _JOINT_SEGMENTS["index"] = _JointSegments(terrace_joints_m)
    total = 0.0
    for j in cached.crossed((xa, ya), (xb, yb)):
        total += terrace_joints_m[j][1]
    return total


def _terrace_steps_nonneg(terrace_joints_m) -> bool:
    """Is every declared step of this joint list >= 0?  Then the terrace
    term can only widen a pair's envelope (``_check_within_shape``)."""
    cached = _JOINT_SEGMENTS.get("nonneg")
    if cached is None or cached[0] is not terrace_joints_m:
        cached = _JOINT_SEGMENTS["nonneg"] = (
            terrace_joints_m,
            all(float(step) >= 0.0 for _pts, step in terrace_joints_m))
    return cached[1]


def _pair_envelope(allowance: float, steps, late, weld, zone_cap,
                   dist: float, tier_shift) -> float:
    """A within-shape pair's allowance after the envelope terms, added in
    the law's order (each ``None`` term is absent): the declared terrace
    steps, the last stage's floor, the weld give, the fan-ramp zone cap
    (``max``, relaxing only), the apron tier's cap shift.  Every step is
    monotone in ``allowance`` and in ``steps``."""
    if steps is not None:
        allowance += steps
    if late is not None:
        allowance += late
    if weld is not None:
        allowance += weld
    if zone_cap is not None:
        allowance = max(allowance, zone_cap * dist)
    if tier_shift is not None:
        allowance += tier_shift
    return allowance


class DeclaredWallSteps:
    """THE DECLARED WALL STEP, read by the zone-strip step families (owner
    RULINGS 2026-10-15b).  A ``wall_terrace`` joint — a pack retaining
    wall (2026-10-03c, 15a (2)) or a walled tunnel mouth (15a (1)(2)) —
    declares its riser; ``adjacent_ground_step`` and ``strip_seam_tear``
    pair two nodes ACROSS that line and read the same step again.  A pair
    whose chord crosses a declared wall line is forgiven up to the LARGEST
    declared step it crosses (never the sum: a mouth publishes several
    overlapping outlines, and summing them would blind the reader); the
    excess still reports, and a pair beside the line that does not cross
    it is ground, not the riser, and reports in full.

    A DECLARED GAP STEP is read the same way (owner RULINGS 2026-10-27y,
    #883: "a step the owner has approved is lawful in the strip checks
    too"): the 08k separation joint between two shapes (``gap: true``,
    ``planar.shapes._gap_joints``, #1084) forgives its declared step."""

    def __init__(self, terrace_joints_ll, ll_to_m) -> None:
        rows = [r for r in (terrace_joints_ll or [])
                if r.get("kind") == WALL_TERRACE_JOINT_KIND or r.get("gap")]
        self.joints = _terrace_joints_to_m(rows, ll_to_m)
        self._index = _JointSegments(self.joints) if self.joints else None

    #: metres: a chord END this close to a declared line STARTS on it —
    #: the identity lattice (``emit.identity`` 0.5 m; at most
    #: ``emit.terrace.straddle_perp_m``).  #1633 round 3 spec §4: the wall's
    #: own outline vertex (KATL ``muro_concreto5``, 33.640676,-84.421729,
    #: the 10.66 m declared step read as a 10.28 m ``adjacent_ground_step``)
    #: is on the line, and a chord from it crosses the step it declares.
    ON_LINE_M = 0.5

    def allowance(self, xa, ya, xb, yb) -> float:
        """The declared step a chord ``a``-``b`` crosses, or starts or ends
        on (0.0 if none)."""
        if self._index is None:
            return 0.0
        hit = set(self._index.crossed((xa, ya), (xb, yb)))
        hit.update(self._index.touched((xa, ya), self.ON_LINE_M))
        hit.update(self._index.touched((xb, yb), self.ON_LINE_M))
        return max((self.joints[j][1] for j in hit), default=0.0)


# ── THE TUNNEL-TRENCH DECLARED-STEP LAW — the census half ───────────
# Spec ``docs/specs/tunnel-trench-law-and-basin-floor-spec.md`` §1.
#
# A basin/tunnel trench is an open pit: the R2 node-split wall between its
# FLOOR plate and its RIM plate is a step BY LAW, and so is the wall
# between its floor and the pavement it cut.  With no ``ROLE_GRADE_LIMITS``
# entry the role fell through to the default cap and every one of those
# contacts priced as a defect — 90.7 % of LEMD's 12,253 census rows and
# 95.7 % of OTHH's 5,871.
#
# THE ONE READER, exactly as the terrace joints above: the facilities
# arrive through the ``basin_facilities`` sidecar key, so the emitter and
# the census price the IDENTICAL declared population.  The allowance is
# the facility's own DECLARED floor→rim drop and only the EXCESS beyond
# it reports — NOT a blanket exemption, which would blind the census to a
# trench born 51 m too deep (LEMD's, 51.5 m below its own rim under a
# 7.02 m body).  That defect gets its own family below instead.
#
# THE JOIN IS THE DECLARED NUMBER, never proximity: the floor plate is
# emitted AT ``floor_m``, so a step row whose LOWER elevation reads back
# that floor (within ``BASIN_DECLARED_FLOOR_MATCH_TOL_M``, the 1-decimal
# emit-rounding step) belongs to that facility.  Where two facilities
# declare the same floor the MOST FAVOURABLE declared drop applies — the
# crown-declaration-gap idiom: a row over cap under EVERY compatible
# declaration still reports in full, so nothing is blinded.

def _basin_facilities_declared(basin_facilities) -> list:
    """Sidecar rows → ``[((floor_min_m, floor_max_m), declared_drop_m, resources,
    body_depth_m, solid_minimum_y_m, lat, lon, emitted_rim_parts), …]``.

    The floor entry is the published ``(floor_min_m, floor_max_m)`` BAND
    (RULINGS 2026-09-10ba; a sidecar without those keys reports
    ``(floor_m, floor_m)``).

    ``emitted_rim_parts`` is the facility's PUBLISHED per-part rim
    elevations, sorted (trench-law Amendment 1) — the numbers
    :func:`_basin_declared_drop` joins a wall row to.  A patch built
    before the basin law carries no key, reads ``None`` and is judged
    exactly as before; one built before Amendment 1 carries no per-part
    list and falls back to the flat declared drop, likewise unchanged."""
    out = []
    for row in (basin_facilities or []):
        try:
            floor_m = float(row["floor_m"])
            rim_m = float(row["rim_law_m"])
        except (KeyError, TypeError, ValueError):
            continue
        # THE FLOOR IS A RANGE (owner RULINGS 2026-09-10ba): a basin floor
        # stands its object's body depth under a rim that follows the
        # pavement, so a tilted rim gives a tilted floor and the join can
        # no longer be one declared number.  A sidecar without the range
        # keys reads ``floor_m`` for both and is judged byte-identically.
        try:
            floor_lo = float(row.get("floor_min_m", floor_m))
            floor_hi = float(row.get("floor_max_m", floor_m))
        except (TypeError, ValueError):
            floor_lo = floor_hi = floor_m
        anchor = row.get("anchor_longitude_latitude") or (None, None)
        try:
            lon, lat = float(anchor[0]), float(anchor[1])
        except (TypeError, ValueError, IndexError):
            lon = lat = None
        body_depth = row.get("body_depth_m")
        solid_minimum = row.get("solid_minimum_y_m")
        try:
            rim_parts = tuple(sorted(
                float(value)
                for value in (row.get("emitted_rim_parts_m") or ())))
        except (TypeError, ValueError):
            rim_parts = ()
        out.append((
            (floor_lo, floor_hi),
            rim_m - floor_lo,
            tuple(row.get("resources") or ()),
            None if body_depth is None else float(body_depth),
            None if solid_minimum is None else float(solid_minimum),
            lat, lon, rim_parts))
    return out


def _basin_declared_drop(basin_declared, way_a, way_b,
                         elev_a: float, elev_b: float) -> float:
    """The DECLARED drop this trench contact is priced against.

    Zero unless one side is a DECLARED TERRAIN PLATE and the contact's
    LOWER elevation reads back a declared facility floor — a pavement↔
    pavement pair, a rim↔rim pair on the DEM band and every patch with no
    basin at all are untouched, so their counts are byte-identical.

    ── THE ALLOWANCE IS PER PART (trench-law spec Amendment 1,
    2026-08-25) ────────────────────────────────────────────────────────
    A facility declares ONE floor and, because the rim band is
    TERRAIN-TRUE (each part samples the DEM at its own centroid), MANY
    rims.  Pricing every wall contact against the flat ``rim_law_m``
    charges the ground's own relief as excess: measured at LEMD_a4, an
    emitted rim of 592.64-595.24 against a 593.03 law value reported
    +930 lawful wall rows, worst 9.23 m, every one of them
    ``tunnel_trench|tunnel_trench``.  OTHH never exposed it — its DEM is
    flat there and the emitted rim IS the law value.

    So the allowance is THAT PART's own published rim minus the
    facility's floor: the greatest published part at or below the row's
    HIGHER elevation (within the emit-rounding tolerance).  The join is
    the DECLARED NUMBER on both sides — the part rims and the floor are
    what the emitter published in the sidecar, and the row's own
    elevations are what it emitted; nothing is matched by proximity.

    EXCESS BEYOND THE PART'S OWN DROP STILL REPORTS IN FULL.  A contact
    a metre deeper than the deepest rim the facility published is a
    metre over, and a floor 50 m below its rim is still fully visible —
    the allowance can never exceed what was declared for that part.
    A facility that published no parts (an older artifact, or one whose
    cut seated no band) keeps the flat declared drop, so every such
    patch is judged exactly as before."""
    if not basin_declared:
        return 0.0
    if (law_role(way_a) not in _DECLARED_PLATE_ROLES
            and law_role(way_b) not in _DECLARED_PLATE_ROLES):
        return 0.0
    lower = elev_a if elev_a < elev_b else elev_b
    higher = elev_a if elev_a > elev_b else elev_b
    best = 0.0
    for (floor_band, drop_m, _res, _bd, _sm, _la, _lo,
         rim_parts) in basin_declared:
        floor_lo, floor_hi = floor_band
        if not (floor_lo - _BASIN_FLOOR_MATCH_TOL_M <= lower
                <= floor_hi + _BASIN_FLOOR_MATCH_TOL_M):
            continue
        allowance = drop_m
        if rim_parts:
            # The greatest published part this contact can belong to.
            # ``rim_parts`` is sorted, so the last one at or below the
            # row's high side (plus the emit-rounding step) is it.
            part = None
            for value in rim_parts:
                if value <= higher + _BASIN_FLOOR_MATCH_TOL_M:
                    part = value
                else:
                    break
            if part is not None:
                # REPLACES the flat drop, never max'd with it: the part's
                # own published rim IS the law at this contact
                # (Amendment 1 item 1).  A facility whose parts all sit
                # BELOW its law rim is therefore held to what it actually
                # emitted, which is the point.
                allowance = part - floor_lo
        if allowance > best:
            best = allowance
    return best


# The synthetic way a basin-facility finding prints and sides through (the
# ``_TERRACE_JOINT_WAY`` pattern: ``_label``/``row_side`` read a Way, and a
# bare ``None`` would crash the reporter on a class that must be heard).
_BASIN_FACILITY_WAY = Way("basin_facility", "tunnel_trench",
                          "basin_facility", "", [], [],
                          {"role": "tunnel_trench"})


#: §45 (owner RULINGS 2026-09-15i) — THE OPEN CHANNEL's materiality.
#: The spec states both families at +/- 0.01 m.
_CHANNEL_TOL_M = 0.01


def _channel_facilities_declared(channel_facilities) -> list:
    """Sidecar rows -> ``[(id, [(lat, lon, floor z), ...], floor_ref,
    wall_ref), ...]``.

    The profile is the RECORD's own ``Channel.floor_z(s)`` per axis
    station, published by ``pipeline/publication.channel_facilities`` —
    the same call ``constraints/channel.channels`` stated the pin with, so
    the family judges the emitted floor against the stated row and never
    against a second arithmetic.  A patch built before §45 carries no key,
    reads ``None``, and every count below is byte-identical on it."""
    out = []
    for rec in (channel_facilities or []):
        if not isinstance(rec, dict):
            continue
        prof = []
        for item in rec.get("floor_profile") or ():
            try:
                prof.append((float(item[0]), float(item[1]), float(item[2])))
            except (TypeError, ValueError, IndexError):
                continue
        if not prof:
            continue
        cid = str(rec.get("id") or "")
        out.append((cid, prof,
                    "channel_floor:" + cid.split(":")[-1],
                    "channel_wall:" + cid.split(":")[-1]))
    return out


def _channel_declared_at(prof, lat: float, lon: float) -> Optional[float]:
    """§45 (17) (owner RULINGS 2026-09-15bo): the record's floor over a
    point, read THE WAY THE FLOOR WAS STATED — the profile's ``z(s)`` at
    the vertex's own AXIS STATION.

    The published profile's points ARE the axis stations the record was
    stated over, so the polyline through them is the axis and the
    cumulative chord length is ``s``.  ONE READING WITH
    ``auto_patch_v2.verify.channel._declared_at``, which states the same
    law for the build's own verify: the first arm took "the two nearest
    stations", which off the centreline picks two on the SAME side and
    answers a different number over the whole width of the corridor —
    measured at KDFW 2026-09-16, 85 census rows against the build
    verify's 55 on one surface."""
    if not prof:
        return None
    if len(prof) == 1:
        return prof[0][2]
    # the axis in local metres about the query point
    cos0 = math.cos(math.radians(lat))
    pts = [((lo - lon) * 6378137.0 * math.radians(1.0) * cos0,
            (la - lat) * 6378137.0 * math.radians(1.0)) for la, lo, _z in prof]
    zs = [float(z) for _la, _lo, z in prof]
    ss = [0.0]
    for a, b in zip(pts, pts[1:]):
        ss.append(ss[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    best_s = None
    best_d = None
    for i, (a, b) in enumerate(zip(pts, pts[1:])):
        dx, dy = b[0] - a[0], b[1] - a[1]
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 <= 1e-12 else max(0.0, min(1.0, (-a[0] * dx - a[1] * dy) / L2))
        qx, qy = a[0] + dx * t, a[1] + dy * t
        d = math.hypot(qx, qy)
        if best_d is None or d < best_d:
            best_d, best_s = d, ss[i] + t * math.hypot(dx, dy)
    if best_s is None:
        return None
    if best_s <= ss[0]:
        return zs[0]
    if best_s >= ss[-1]:
        return zs[-1]
    for i in range(len(ss) - 1):
        if ss[i] <= best_s <= ss[i + 1]:
            span = ss[i + 1] - ss[i]
            if span <= 1e-9:
                return zs[i]
            return zs[i] + (zs[i + 1] - zs[i]) * ((best_s - ss[i]) / span)
    return zs[-1]


def _hav_m(lat0: float, lon0: float, lat1: float, lon1: float) -> float:
    cos0 = math.cos(math.radians(lat0))
    return math.hypot(math.radians(lon1 - lon0) * 6378137.0 * cos0,
                      math.radians(lat1 - lat0) * 6378137.0)


def _channel_ramps_declared(channel_facilities) -> dict:
    """Sidecar rows -> ``{channel id: {ramp number: [(lat, lon, z), ...]}}``:
    each exit ramp's long section (#2127 R3 A4); empty before it."""
    from auto_patch_v2.geom.channel_declared import ramp_index
    out: dict = {}
    for rec in (channel_facilities or []):
        if not isinstance(rec, dict):
            continue
        for r in rec.get("ramps") or ():
            k = ramp_index(str(r.get("ref") or ""))
            if k is not None:
                out.setdefault(str(rec.get("id") or ""), {})[k] = [
                    (float(a), float(b), float(z)) for a, b, z in r.get("stations_ll") or ()]
    return out


def _channel_ramp_declared_at(ref: str, ramps: dict, prof, lat: float, lon: float
                              ) -> Optional[float]:
    """The ONE declared-floor reading (``auto_patch_v2.geom.channel_declared``)
    on the sidecar: a ramp part's own long section in local metres about the
    point, else :func:`_channel_declared_at`."""
    from auto_patch_v2.geom.channel_declared import declared_floor_z
    m = 6378137.0 * math.radians(1.0)
    kx = m * math.cos(math.radians(lat))
    local = {n: [((lo - lon) * kx, (la - lat) * m, z) for la, lo, z in st]
             for n, st in (ramps or {}).items()}
    return declared_floor_z(ref, 0.0, 0.0, lambda _x, _y: _channel_declared_at(prof, lat, lon),
                            local)


def _check_channel_floor_at_declaration(ways, nodes, channel_declared,
                                        ramps=None) -> List[Violation]:
    """§45 (3): every emitted channel-floor vertex stands at the record's
    own declared profile, within ``_CHANNEL_TOL_M``.

    A row means the solve moved the floor off the datum the channel
    DECLARED — the pack's floor plate (i), a credible lidar inset's DTM
    floor (ii), or the deck top less ``bridge.clearance_m`` (iii).  A
    ``tunnel_trench`` way whose ref is a BASIN's (``basin_floor:``) is not
    in this population at all: §24's own family judges it."""
    out: List[Violation] = []
    if not channel_declared:
        return out
    for cid, prof, floor_ref, _wall_ref in channel_declared:
        for w in ways:
            if w.role != "tunnel_trench" or not w.ref.startswith(floor_ref):
                continue
            for nid, z in zip(w.nids, w.elevs):
                if z is None or nid not in nodes:
                    continue
                lat, lon = nodes[nid]
                want = _channel_ramp_declared_at(w.ref, (ramps or {}).get(cid), prof, lat, lon)
                if want is None or abs(z - want) <= _CHANNEL_TOL_M:
                    continue
                v = Violation(grade_pct=0.0, excess_pct=0.0, distance_m=0.0,
                              de_m=abs(z - want), way_a=w, way_b=w,
                              pt_a=(0.0, 0.0), pt_b=(0.0, 0.0),
                              elev_a=z, elev_b=want)
                v.lat, v.lon = lat, lon
                out.append(v)
    return out


def _channel_ledge_pins(channel_facilities) -> list:
    """Sidecar rows -> ``[(lat, lon, z), ...]``: every visible cut's declared
    LEDGE PINS (spec object-gate-member-floors §4.6); empty before it."""
    out = []
    for rec in (channel_facilities or []):
        for q in (rec.get("ledge_pins") or ()) if isinstance(rec, dict) else ():
            try:
                out.append((float(q[0]), float(q[1]), float(q[2])))
            except (TypeError, ValueError, IndexError):
                continue
    return out


def _check_channel_crest_at_edge(ways, nodes, channel_declared,
                                 tol_m: float, ledge_pins=()) -> List[Violation]:
    """§45 (5): a channel's crest IS the governed cell's emitted level at
    the corridor edge -- ``crest = "design"``, never ``DEM(x, y)``, which
    at LGAV stands 2-4 m under the real rim.

    A crest node the governed ground SHARES is one node and one value by
    construction and is skipped.  The population judged is the crest node
    standing within ``tol_m`` of a governed non-structure node WITHOUT
    sharing its id -- where the weld did not join them and a step could
    hide.  A crest node on bare adjacent ground has no governed
    neighbour: it is not judged, because (5) forbids pinning it at the
    DEM and the zone laws govern it.  A crest node within ``tol_m`` of a
    declared LEDGE PIN is judged against the pin (``ledge_pins``)."""
    out: List[Violation] = []
    if not channel_declared:
        return out
    wall_refs = tuple(wr for _c, _p, _f, wr in channel_declared)
    crest = [w for w in ways
             if w.role == "retaining_wall" and w.ref.startswith(wall_refs)]
    if not crest:
        return out
    crest_ids = {nid for w in crest for nid in w.nids}
    ground = []
    for w in ways:
        if w.role in _CHANNEL_STRUCTURE_ROLES:
            continue
        for nid, z in zip(w.nids, w.elevs):
            if z is None or nid in crest_ids or nid not in nodes:
                continue
            ground.append((nodes[nid][0], nodes[nid][1], z, w))
    if not ground:
        return out
    for w in crest:
        for nid, z in zip(w.nids, w.elevs):
            if z is None or nid not in nodes:
                continue
            lat, lon = nodes[nid]
            pin = min(((_hav_m(lat, lon, pla, plo), pz) for pla, plo, pz in ledge_pins),
                      default=None)
            if pin is not None and pin[0] <= tol_m:
                if abs(z - pin[1]) > _CHANNEL_TOL_M:
                    v = Violation(grade_pct=0.0, excess_pct=0.0, distance_m=pin[0],
                                  de_m=abs(z - pin[1]), way_a=w, way_b=w,
                                  pt_a=(0.0, 0.0), pt_b=(0.0, 0.0),
                                  elev_a=z, elev_b=pin[1])
                    v.lat, v.lon = lat, lon
                    out.append(v)
                continue
            best = None
            for gla, glo, gz, gw in ground:
                d = _hav_m(lat, lon, gla, glo)
                if d <= tol_m and (best is None or d < best[0]):
                    best = (d, gz, gw)
            if best is None or abs(z - best[1]) <= _CHANNEL_TOL_M:
                continue
            v = Violation(grade_pct=0.0, excess_pct=0.0, distance_m=best[0],
                          de_m=abs(z - best[1]), way_a=w, way_b=best[2],
                          pt_a=(0.0, 0.0), pt_b=(0.0, 0.0),
                          elev_a=z, elev_b=best[1])
            v.lat, v.lon = lat, lon
            out.append(v)
    return out


#: The roles a channel crest may NOT take its value from: every structure
#: role (its own bank, its own floor, and any tunnel / door / wall-corridor
#: ramp beside it).  The crest reads the GOVERNED GROUND at the edge.
_CHANNEL_STRUCTURE_ROLES = ("tunnel_trench", "retaining_wall", "tunnel_ramp",
                            "door_ramp", "wall_corridor_ramp", "garage_ramp")


def _check_basin_floor_declaration(basin_declared) -> List[Violation]:
    """THE DECLARATION ITSELF, judged (spec §1.1 + §2.2).

    The step law above prices every trench contact against the facility's
    OWN declared floor→rim drop — so a facility that declared an absurd
    drop would exempt its own absurdity.  This is the check that stops
    that: the record carries TWO instruments for one bottom, the deepest
    SOLID witness (``solid_minimum_y_m``) and the deck-face body depth
    (``body_depth_m``), and where they disagree by more than
    ``config.BASIN_FLOOR_DISAGREEMENT_M`` the floor this facility was cut
    to is not evidenced by its own geometry.

    ONE THRESHOLD, both halves: the emitter's §2.2 gate refuses that
    witness at cut time and this reports any that still reach a patch —
    an old artifact, a build with the gate's law changed underneath it, or
    a facility the gate did not cover.  A LEMD-class facility (floor 51.5 m
    below its declared rim under a 7.02 m body) reports one row of 42.98 m;
    every OTHH basin agrees within 0.4 m and reports nothing."""
    out: List[Violation] = []
    for (floor_band, drop_m, res, body_depth, solid_minimum,
         lat, lon, _rim_parts) in (basin_declared or []):
        if body_depth is None or solid_minimum is None:
            continue
        disagreement = abs(solid_minimum + body_depth)
        if disagreement <= _BASIN_FLOOR_DISAGREEMENT_M:
            continue
        way = Way("basin_facility", "tunnel_trench",
                  ",".join(str(r).split("/")[-1] for r in res)
                  or "basin_facility",
                  "", [], [], {"role": "tunnel_trench"})
        v = Violation(
            grade_pct=0.0,
            excess_pct=0.0,
            distance_m=0.0,
            de_m=disagreement,
            way_a=way, way_b=way,
            pt_a=(0.0, 0.0), pt_b=(0.0, 0.0),
            elev_a=floor_band[0], elev_b=floor_band[0] + drop_m)
        v.lat, v.lon = lat, lon
        out.append(v)
    return out


#: §16g (10) (6)/(8): the pad's own SLOPE CEILING — what the skirt is
#: allowed to bend by to reach an airside edge — and the census's own
#: rounding envelope.  Read from the engine's law where it is importable;
#: the bare-patch CLI keeps the shipped values.
try:                                                    # pragma: no cover
    from auto_patch_v2.law import tables as _V2_TABLES
    _V2_T = _V2_TABLES.load_default().tables
    _PAD_SLOPE_MAX = float(_V2_T.emit.within_shape.pad_slope_max)
    _HARD_TOL_M = float(_V2_T.emit.design.hard_tol_m)
except Exception:                                       # pragma: no cover
    _PAD_SLOPE_MAX = 0.01
    _HARD_TOL_M = 0.02


def _planar_relief(pts: List[Tuple[float, float]],
                   offs: List[Optional[float]]) -> Optional[List[float]]:
    """A SLOPED BASE's plane offsets, or ``None`` — THE engine reader
    (``auto_patch_v2.verify.pads.planar_relief``; one reading, both
    readers)."""
    from auto_patch_v2.verify.pads import planar_relief
    return planar_relief(pts, offs)


def _check_pad_airside_weld(ways, nodes, ll_to_m, cap: float,
                            tol_m: float,
                            relief: Optional[Dict[str, float]] = None) -> List[Violation]:
    """§16g (10) (6)/(8) EVERY PAD SHARING AN EDGE WITH AIRSIDE WELDS
    SMOOTHLY TO IT (owner RULINGS 2026-09-14ai, verbatim: *"be sure all
    pads sharing an edge with airside must weld smoothly to the
    airside"*; the threshold restated by 14aj) — CRITICAL.

    THE STEP ITSELF IS ZERO BY CONSTRUCTION and that is not what this
    measures.  A pad and an apron that share an edge share its NODES, and
    a node carries ONE value (09-01g, "contact = value"), so the emitted
    step across a welded edge is 0.000 m however the solve went.

    What CAN go wrong is the pad being unable to REACH that edge.  §16g
    (10) (8) makes the pad FLAT across its interior and its non-airside
    rim and lets it BEND to meet the pavement it touches — but only
    within its own slope ceiling (``[emit.within_shape] pad_slope_max``,
    1 %).  So the row fires where a vertex the pad SHARES with an airside
    face stands further from another vertex of the same pad than
    ``cap * d`` allows: the skirt could not reach, and 14ai's sentence is
    broken.  ``tol_m`` is the census's own rounding envelope.

    THE FIRST READING WAS AGAINST ``hard_tol_m`` AND IT MEASURED THE
    WRONG THING (round 4): it priced the pad's own least-squares plane
    residual at the shared vertices, which under (8) is exactly the bend
    the law ALLOWS — HECA read 16 rows at DISARM and 36 with the skirt,
    i.e. the instrument counted the law working.  14ai's own words are
    "within the pad's own slope cap", and this is that.

    The join is NODE IDENTITY, never proximity (memory
    `canonical-identity-join`) — the same join
    ``tools/role_edge_census.py`` uses for the shared-edge population.

    ``relief`` (sidecar ``pad_relief``) is read as the solve priced the
    ceiling: a pad on a SLOPED base (owner RULINGS 2026-11-19o (1)) slopes
    with its object and the 1 % is measured from that PLANE — the pad
    whose every node carries a relief that is one plane
    (:func:`_planar_relief`).  A per-FOOT relief is the plate's target
    only (12u): the ceiling, and this reading, stay on the raw values."""
    out: List[Violation] = []
    relief = relief or {}
    if not ways or cap <= 0.0:
        return out
    airside_nodes: Dict[str, "Way"] = {}
    for w in ways:
        if effective_role(w) in _NO_STEP_AIRSIDE_ROLES:
            for nid in w.nids:
                airside_nodes.setdefault(nid, w)
    if not airside_nodes:
        return out
    per_ref: Dict[str, List["Way"]] = {}
    for w in ways:
        if effective_role(w) == "building" and w.ref \
                and not _is_platform_collar(w):
            # unit-platform spec §3 P20: a platform COLLAR is the 1:3 bank
            # between the weld and the platform — never a plate to bend
            per_ref.setdefault(str(w.ref), []).append(w)
    for ref, group in sorted(per_ref.items()):
        pts: List[Tuple[float, float]] = []
        zs: List[float] = []
        nid_of: List[str] = []
        shared: List[int] = []
        seen: set = set()
        for w in group:
            for k, nid in enumerate(w.nids):
                if nid in seen or nid not in nodes:
                    continue
                z = w.elevs[k] if k < len(w.elevs) else None
                if z is None:
                    continue
                seen.add(nid)
                pts.append(ll_to_m(*nodes[nid]))
                zs.append(float(z))
                nid_of.append(nid)
                if nid in airside_nodes:
                    shared.append(len(pts) - 1)
        if len(pts) < 2 or not shared:
            continue
        plane = _planar_relief(pts, [relief.get(n) for n in nid_of])
        if plane is not None:
            zs = [z - o for z, o in zip(zs, plane)]
        # the pad's own pairs, decimated the way the plate itself is
        step = max(1, len(pts) // 64)
        others = list(range(0, len(pts), step))
        worst = 0.0
        at = by = -1
        for i in shared:
            xi, yi = pts[i]
            for j in others:
                if j == i:
                    continue
                xj, yj = pts[j]
                d = math.hypot(xi - xj, yi - yj)
                if d <= 0.0:
                    continue
                excess = abs(zs[i] - zs[j]) - cap * d
                if excess > worst:
                    worst, at, by = excess, i, j
        if at < 0 or worst <= tol_m:
            continue
        pad = Way("pad_airside_weld", "building",
                  f"{ref} -> {airside_nodes[nid_of[at]].ref or airside_nodes[nid_of[at]].wid}",
                  "", [], [], {"role": "building"})
        v = Violation(grade_pct=0.0, excess_pct=0.0,
                      distance_m=math.hypot(pts[at][0] - pts[by][0],
                                            pts[at][1] - pts[by][1]),
                      de_m=worst, way_a=pad, way_b=pad,
                      pt_a=(0.0, 0.0), pt_b=(0.0, 0.0),
                      elev_a=zs[by], elev_b=zs[at])
        v.lat, v.lon = nodes[nid_of[at]]
        out.append(v)
    return out


#: §16g (10) (3): the sidecar key the declared defect set arrives on.
_PAD_CLUSTER_MISMATCH_KEY = "pad_cluster_mismatch"


from check_grade_lib.families.pad_cluster_mismatch import (  # noqa: E402,F401,I001
    _check_pad_cluster_mismatch,
)
from check_grade_lib.families import pad_cluster_mismatch as _fam_pad_cluster_mismatch  # noqa: E402,I001


# ── §38 THE TILE SEAM IS A PIN, VALIDATOR HALF (owner RULINGS
# 2026-09-13ah / 13am / 13an; spec design-surface-spec §38 (5)) ─────
# TWO families, both sidecar-declared like ``eat_ceiling`` above: the
# solve publishes WHERE the seam pins are and WHAT VALUE each holds
# (``seam_pins`` = ``[lat, lon, dem_z]``) and how wide the band is
# (``seam_half_width_m``), so the census and the solve read ONE
# declaration of the seam instead of two derivations of the graticule.
# A patch with no key (v1's own output, or a v2 patch predating §38)
# reports nothing, exactly as before.

from check_grade_lib.families.pad_airside_renode import (  # noqa: E402,F401,I001
    _check_pad_airside_renode,
    _RENODE_WAYS,
)
from check_grade_lib.families import pad_airside_renode as _fam_pad_airside_renode  # noqa: E402,I001


from check_grade_lib.families.jetway_strip import (  # noqa: E402,F401,I001
    _check_jetway_strip,
    _JETWAY_STRIP_TOL_M,
)
from check_grade_lib.families import jetway_strip as _fam_jetway_strip  # noqa: E402,I001
from check_grade_lib.families import frontage_level as _fam_frontage_level  # noqa: E402,I001


def _is_platform_collar(w) -> bool:
    """A pad's 1:3 BANK way: a platform COLLAR (unit-platform spec §1 (3),
    ref ``<pad>#collar``) or an inter-block terrace STRIP (spec §56 (3),
    ``<unit>/b<k>#strip``) — ``auto_patch_v2.model.planar.is_bank_ref``."""
    return str(getattr(w, "ref", "") or "").endswith(("#collar", "#strip"))


from check_grade_lib.families.unit_platform import (  # noqa: E402,F401,I001
    _check_platform_rim_relief,
    _platform_way,
)


from check_grade_lib.families.pad_frontage import (  # noqa: E402,F401,I001
    _check_pad_frontage,
)
from check_grade_lib.families import pad_frontage as _fam_pad_frontage  # noqa: E402,I001


from check_grade_lib.families.hard_conflict import (  # noqa: E402,F401,I001
    _check_hard_conflict,
)
from check_grade_lib.families import hard_conflict as _fam_hard_conflict  # noqa: E402,I001


from check_grade_lib.families.unit_platform import (  # noqa: E402,F401,I001
    _check_platform_refused,
)
from check_grade_lib.families import unit_platform as _fam_unit_platform  # noqa: E402,I001


from check_grade_lib.families.seam_residual import (  # noqa: E402,F401,I001
    _check_seam_residual,
    _SEAM_RESIDUAL_TOL_M,
)
from check_grade_lib.families import seam_residual as _fam_seam_residual  # noqa: E402,I001


from check_grade_lib.families.road_coverage_join import (  # noqa: E402,F401,I001
    _check_road_coverage_join,
    _ROAD_JOIN_TOL_M,
)
from check_grade_lib.families import road_coverage_join as _fam_road_coverage_join  # noqa: E402,I001
from check_grade_lib.families import deck_end_flush as _fam_deck_end_flush  # noqa: E402,I001
from check_grade_lib.families import pack_bridge_under_deck as _fam_pack_bridge  # noqa: E402,I001
from check_grade_lib.families import deck_floor_pinch as _fam_deck_pinch  # noqa: E402,I001
from check_grade_lib.families import wall_face_step as _fam_wall_face  # noqa: E402,I001


#: §37 (11) (5): the ``out_of_scope`` stamp of a ``sea_wall`` row.  The
#: wall is the LAW, not a defect — the family NAMES it (the drop, the
#: level, the length) and never adjudicates it.
SEA_WALL_OUT_OF_SCOPE = "sea_wall_is_the_law"
#: §37 (11) (5): the stamp a ``strip_seam_tear`` / ``adjacent_ground_step``
#: row wears when BOTH its vertices stand on the shore — "the tear IS the
#: wall".
SEA_WALL_TEAR_OUT_OF_SCOPE = "sea_wall"
#: #2072 (spec ``2072-kiah-deck-trench-spec.md``, census row): the stamp a
#: ``strip_seam_tear`` / ``adjacent_ground_step`` row wears when one of its
#: ways is a hard deck's own ground (``deck_ground:<object>``,
#: ``planar/deck_bridge.deck_ground``): the bank from the deck down to the
#: trench floor and the band at the deck's edge, under the deck object --
#: the cut's step, not a graded-band defect.
DECK_GROUND_TEAR_OUT_OF_SCOPE = "deck_ground_is_the_cut"
#: the ref prefix of that ground (``auto_patch_v2.model.structures.DECK_GROUND_REF``)
DECK_GROUND_REF_PREFIX = "deck_ground:"
#: How far from a shore segment a vertex may stand and still BE on it.
#: The identity quantum, so this is the 11-dp join and not a proximity
#: match (``SHARED_VERTEX_TOL_M`` is the census's own weld tolerance).
SEA_WALL_ON_SHORE_M = 0.5


def _shore_index(shore_edges_ll, ll_to_m):
    """The shore segments in the layout metre frame, for the two §37 (11)
    (5) readings.  ``None`` when the patch declares no ``shore_edges``
    (every patch built before §39 (1))."""
    if not shore_edges_ll:
        return None
    segs = []
    for e in shore_edges_ll:
        if len(e) < 4:
            continue
        try:
            a = ll_to_m(float(e[0]), float(e[1]))
            b = ll_to_m(float(e[2]), float(e[3]))
        except (TypeError, ValueError):
            continue
        # #1177: the fifth field is the water line's level there (an
        # inland body's bank terrain, the sea's 0); absent, the sea's 0
        try:
            lvl = float(e[4]) if len(e) > 4 else 0.0
        except (TypeError, ValueError):
            lvl = 0.0
        segs.append((a, b, lvl))
    return _ShoreSegments(segs) if segs else None


class _ShoreSegments(list):
    """The shore segments with a cell index over their boxes (#2008: every
    ring edge of the patch against every shore segment).  ``near`` gives
    the indices, ascending, of the segments whose box comes within
    ``reach_m`` of a point — every segment that point can lie ON — so a
    "first segment it lies on" walk over them finds the same one."""

    CELL_M = 50.0
    #: a segment spanning more cells than this is always a candidate
    MAX_CELLS = 4096

    def __init__(self, segs) -> None:
        super().__init__(segs)
        self._grid: Dict[Tuple[int, int], list] = defaultdict(list)
        self._always: list = []
        c = self.CELL_M
        for k, ((ax, ay), (bx, by), _lvl) in enumerate(segs):
            box = (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
            if not all(map(math.isfinite, box)):
                self._always.append(k)
                continue
            gx0, gy0 = int(box[0] // c), int(box[1] // c)
            gx1, gy1 = int(box[2] // c), int(box[3] // c)
            if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) > self.MAX_CELLS:
                self._always.append(k)
                continue
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    self._grid[(gx, gy)].append(k)

    def near(self, pt, reach_m: float):
        """Candidate segment indices for ``pt``, ascending; ``None`` when
        the point cannot be placed in the index (read every segment)."""
        x, y = pt
        r = float(reach_m) + 1.0
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(r)):
            return None
        c = self.CELL_M
        ks = set(self._always)
        for gx in range(int((x - r) // c), int((x + r) // c) + 1):
            for gy in range(int((y - r) // c), int((y + r) // c) + 1):
                ks.update(self._grid.get((gx, gy), ()))
        return sorted(ks)


def _on_shore(pt, segs, tol_m: float) -> bool:
    """``pt`` (metres) lies ON one of ``segs`` within ``tol_m``."""
    return _shore_level(pt, segs, tol_m) is not None


def _shore_level(pt, segs, tol_m: float):
    """The water line's level of the first of ``segs`` ``pt`` (metres) lies
    ON within ``tol_m``; ``None`` when it lies on none."""
    x, y = pt
    near = segs.near(pt, tol_m) if isinstance(segs, _ShoreSegments) else None
    for (ax, ay), (bx, by), lvl in (segs if near is None
                                    else (segs[k] for k in near)):
        vx, vy = bx - ax, by - ay
        l2 = vx * vx + vy * vy
        t = 0.0 if l2 < 1e-18 else max(0.0, min(
            1.0, ((x - ax) * vx + (y - ay) * vy) / l2))
        dx, dy = x - (ax + t * vx), y - (ay + t * vy)
        if dx * dx + dy * dy <= tol_m * tol_m:
            return lvl
    return None


def _check_sea_wall(shore_edges_ll, nodes, ways, ll_to_m,
                    water_level_m: float = 0.0) -> List[Violation]:
    """§37 (11) (2)/(3)/(5) A PAVEMENT AT THE WATER IS A SEA WALL (owner
    RULINGS 2026-09-15f item 2; Fable 2026-09-15i).

    Every emitted ring EDGE whose BOTH vertices stand ON the shore
    linework the patch declares (sidecar ``shore_edges``, the SAME
    witness the §39 (1) weld ran against and the same product the mesh
    constrains) is a sea wall: the patch's land ends there at its own
    level and the tile's water stands at ``water_level_m`` beside it, so
    the mesh's Round 7 / R17-3 seawall breaklines make the face vertical.

    The row NAMES the wall — ``de_m`` the DROP to the water,
    ``distance_m`` the wall's LENGTH, ``elev_a`` the quay LEVEL — and is
    stamped :data:`SEA_WALL_OUT_OF_SCOPE`, because a wall is what the
    owner asked for ("the pavement should drop straight to the water with
    no slope"), not a defect.  Its companion :func:`stamp_sea_wall_tears`
    takes the same edges out of ``strip_seam_tear`` and
    ``adjacent_ground_step``: the tear IS the wall.
    """
    segs = _shore_index(shore_edges_ll, ll_to_m)
    if segs is None:
        return []
    out: List[Violation] = []
    for w in ways:
        n = len(w.nids)
        if n < 2:
            continue
        for k in range(n - 1):
            na, nb = w.nids[k], w.nids[k + 1]
            za, zb = w.elevs[k], w.elevs[k + 1]
            if za is None or zb is None or na not in nodes or nb not in nodes:
                continue
            pa = ll_to_m(*nodes[na])
            pb = ll_to_m(*nodes[nb])
            la = _shore_level(pa, segs, SEA_WALL_ON_SHORE_M)
            lb = _shore_level(pb, segs, SEA_WALL_ON_SHORE_M)
            if la is None or lb is None:
                continue
            water = max(float(water_level_m), (la + lb) / 2.0)
            length = math.hypot(pb[0] - pa[0], pb[1] - pa[1])
            if length <= 0.0:
                continue
            level = (float(za) + float(zb)) / 2.0
            drop = level - water
            if drop <= 0.0:
                continue
            v = Violation(
                grade_pct=0.0, excess_pct=0.0, distance_m=length,
                de_m=drop, way_a=w, way_b=w,
                pt_a=(0.0, 0.0), pt_b=(0.0, 0.0),
                elev_a=level, elev_b=water)
            v.lat, v.lon = nodes[na]
            v.out_of_scope = SEA_WALL_OUT_OF_SCOPE
            out.append(v)
    return out


def stamp_sea_wall_tears(rows, shore_edges_ll, nodes, ll_to_m) -> int:
    """§37 (11) (5): stamp ``out_of_scope`` on every ``strip_seam_tear`` /
    ``adjacent_ground_step`` row whose BOTH vertices stand on the shore —
    "the tear IS the wall".  Returns how many were stamped.

    One reading of "on the shore" for both the family and the exclusion
    (:func:`_on_shore`), so the two can never drift — the census-wrapper
    precedent.  The exclusion is keyed on the patch's own DECLARED shore
    linework, never on a height guess."""
    segs = _shore_index(shore_edges_ll, ll_to_m)
    if segs is None:
        return 0
    n = 0
    for r in rows:
        if getattr(r, "out_of_scope", None) is not None:
            continue
        lat, lon = getattr(r, "lat", None), getattr(r, "lon", None)
        if lat is None or lon is None:
            continue
        if _on_shore(ll_to_m(float(lat), float(lon)), segs,
                     SEA_WALL_ON_SHORE_M):
            r.out_of_scope = SEA_WALL_TEAR_OUT_OF_SCOPE
            n += 1
    return n


def _deck_ground_way(w) -> bool:
    return str(getattr(w, "ref", None) or "").startswith(DECK_GROUND_REF_PREFIX)


def stamp_deck_ground_tears(rows) -> int:
    """#2072: stamp ``out_of_scope`` on every adjacent-ground row that lies
    WHOLLY in a hard deck's cut -- one of its ways is the deck's own ground
    and every other is deck ground or a structure (trench, wall, ramp:
    :data:`_CHANNEL_STRUCTURE_ROLES`).  A row against a pad, a pavement or a
    zone is never stamped (the cut never excuses its neighbours).  Measured
    and named (:data:`DECK_GROUND_TEAR_OUT_OF_SCOPE`), never adjudicated.
    Returns how many."""
    n = 0
    for r in rows:
        if getattr(r, "out_of_scope", None) is not None:
            continue
        ways = [w for w in (getattr(r, k, None) for k in ("way_a", "way_b", "way_v", "way_e"))
                if w is not None]
        if any(_deck_ground_way(w) for w in ways) and all(
                _deck_ground_way(w) or getattr(w, "role", None) in _CHANNEL_STRUCTURE_ROLES
                for w in ways):
            r.out_of_scope = DECK_GROUND_TEAR_OUT_OF_SCOPE
            n += 1
    return n


def _check_bank_across_seam(seam_half_width_m, seam_pins_ll, nodes,
                            bank_ways) -> List[Violation]:
    """§38 (3) NO BANK ALONG A SEAM: a ``bank_foot`` node inside the band.

    "The coverage edge at a tile seam is a pin line already at the DEM, so
    the transition there is zero by construction, and any bank chain
    crossing the seam is a defect" (owner 13ah).  The measured class is
    13an's: bank chain ``bank:2`` followed a ~1.6 mm crack 0.0237 m east of
    the meridian, ``write_tile_pieces`` wrote it into the east piece, and
    Triangle4XP split that one 5.32 m segment 16,298 times against the
    unsplittable tile border — the SPLP texture tear.  One node inside the
    band is the whole defect, so the family prices NODES, not chains.

    The band is the LAW's (``seam_half_width_m``, published by the solve);
    the lines are the integer graticule values the airport actually
    CROSSES — read from the seam pins where the sidecar carries them
    (13am: the pins ARE the band edges) and from the patch's own extent
    otherwise, exactly as :func:`_seam_lines` already does.  A patch with
    no ``seam_half_width_m`` key reports nothing.

    ``bank_ways`` is the ``bank_foot`` channel of ``_parse_osm``'s
    ``feature_out``: a bank foot is ROLE-LESS (it IS the terrain and
    carries no grade law of its own), so it never enters ``ways`` and a
    reader that walked ``ways`` would price nothing at all.
    """
    if not seam_half_width_m or float(seam_half_width_m) <= 0.0:
        return []
    half = float(seam_half_width_m)
    lats, lons = _seam_lines(nodes)
    for pin in (seam_pins_ll or []):
        try:
            pla, plo = float(pin[0]), float(pin[1])
        except (TypeError, ValueError, IndexError):
            continue
        # the pin sits ONE half width off its line: round to the line
        if abs(pla - round(pla)) * _M_PER_DEG_LAT <= half * 1.5:
            lats.add(round(pla))
        mlon = _M_PER_DEG_LAT * max(0.05, math.cos(math.radians(pla)))
        if abs(plo - round(plo)) * mlon <= half * 1.5:
            lons.add(round(plo))
    if not lats and not lons:
        return []
    out: List[Violation] = []
    for w in bank_ways:
        for nid, z in zip(w.nids, w.elevs):
            if nid not in nodes:
                continue
            lat, lon = nodes[nid]
            mlon = _M_PER_DEG_LAT * max(0.05, math.cos(math.radians(lat)))
            d = min([abs(lat - L) * _M_PER_DEG_LAT for L in lats]
                    + [abs(lon - L) * mlon for L in lons])
            if d > half:
                continue
            v = Violation(
                grade_pct=0.0, excess_pct=0.0, distance_m=d,
                de_m=half - d, way_a=w, way_b=w,
                pt_a=(0.0, 0.0), pt_b=(0.0, 0.0),
                elev_a=0.0 if z is None else float(z),
                elev_b=0.0 if z is None else float(z))
            v.lat, v.lon = lat, lon
            out.append(v)
    return out


#: §34 (10) THE ROAD MARGIN IS GENERAL (owner RULINGS 2026-09-14bd): the
#: RAMP family a ramp-in-road row prices.  Read from the LAW — v2's
#: structure roles ARE the ramp roles (``tunnel_ramp``, ``door_ramp``,
#: ``wall_corridor_ramp``, ``garage_ramp``) — so the census and the
#: emitter cannot drift; the literal is the no-engine fallback for the
#: bare-patch CLI only, and it is what the twin asserts against.
try:                                                    # pragma: no cover
    from auto_patch_v2.law import tables as _V2_RAMP_T
    _V2_RAMP_LAW = _V2_RAMP_T.load_default()
    _RAMP_ROLES = frozenset(r for r in _V2_RAMP_T.governed_roles(_V2_RAMP_LAW)
                            if _V2_RAMP_T.is_structure_role(_V2_RAMP_LAW, r))
except Exception:                                       # pragma: no cover
    _RAMP_ROLES = frozenset({"tunnel_ramp", "door_ramp", "wall_corridor_ramp",
                             "garage_ramp"})


#: §34 (13) (1) A STRUCTURE RAMP IS GRADED ALONG ITS AXIS (Fable
#: 2026-09-15; RULINGS 2026-09-15u).  ONE derivation with the engine's own
#: ``auto_patch_v2.verify.within.ring_route_m`` — imported, never
#: re-spelled (the census-wrapper precedent).  The literal below is the
#: no-engine fallback for the bare CLI, and the twin asserts the two agree
#: on the same ring.
try:                                                    # pragma: no cover
    from auto_patch_v2.verify.within import ring_route_m as _ring_route_m
except Exception:                                       # pragma: no cover
    def _ring_route_m(xy, i, j):
        n = len(xy)
        if n < 3 or i == j:
            return 0.0
        tot = []
        for step in (1, -1):
            acc, k = 0.0, i
            while k != j:
                nx = (k + step) % n
                acc += math.hypot(xy[nx][0] - xy[k][0], xy[nx][1] - xy[k][1])
                k = nx
            tot.append(acc)
        return min(tot)


def _check_ramp_in_road(ways, nodes, ll_to_m) -> List[Violation]:
    """§34 (10) NO RAMP VERTEX INSIDE A ROAD RIBBON (owner RULINGS
    2026-09-14bd: "we should generalize this to allow this margin for
    ramps arriving at a road, not special case it for OTHH").

    Every ramp that arrives at a road ends at the road's TRUE EDGE — the
    centreline offset by the road's half-width toward the ramp — so the
    road ribbon is never cut.  This is the reading of that: a vertex of a
    RAMP face standing INSIDE a road face.

    CRITICAL, and a PRESENCE family (``cockpit = "keepout"``): one vertex
    inside the ribbon is the whole defect whatever its elevation — the
    road it cuts is a lane of carriageway, and the pinch the ramp is in
    does not license taking it.

    A vertex WELDED to the ribbon's edge is not inside it: the ramp ending
    AT the road edge is exactly what the law asks for, and the emitted
    identity puts that vertex on the boundary.  The line is the census's
    own weld tolerance (``SHARED_VERTEX_TOL_M``, the law's "these two
    vertices are one node" predicate), never a proximity semantic
    invented here.

    Measured at OTHH: 0 in the owner's 1.0.335 patch and 0 after — the
    family is the GUARD on the derivation (``planar/wall_corridor_ramps.
    road_true_edge``), not a defect count.
    """
    from shapely.geometry import Point, Polygon
    roads = []
    for w in ways:
        if law_role(w) not in _ROAD_FAMILY_ROLES:
            continue
        pts = [ll_to_m(*nodes[n]) for n in w.nids if n in nodes]
        if len(pts) < 4:
            continue
        try:
            g = Polygon(pts)
            if not g.is_valid:
                g = g.buffer(0)
        except Exception:                                 # pragma: no cover
            continue
        if not g.is_empty:
            roads.append((g, w))
    if not roads:
        return []
    out: List[Violation] = []
    for w in ways:
        if law_role(w) not in _RAMP_ROLES:
            continue
        for nid in dict.fromkeys(w.nids):
            if nid not in nodes:
                continue
            lat, lon = nodes[nid]
            p = Point(ll_to_m(lat, lon))
            for g, rw in roads:
                if not g.contains(p):
                    continue
                depth = p.distance(g.exterior)
                if depth <= SHARED_VERTEX_TOL_M:
                    continue
                v = Violation(
                    grade_pct=0.0, excess_pct=0.0, distance_m=depth,
                    de_m=depth, way_a=w, way_b=rw,
                    pt_a=(0.0, 0.0), pt_b=(0.0, 0.0), elev_a=0.0, elev_b=0.0)
                v.lat, v.lon = lat, lon
                out.append(v)
                break
    return out


# ── THE UNIVERSAL PAVEMENT CAP (owner RULINGS 2026-09-29ac, issue #105) ──
#: The ROAD grade cap — "the steepest cap in the law" — and the PAVEMENT
#: roles it is the fallback ceiling of.  Read from the v2 LAW (one
#: accessor, ``law.tables.pavement_fallback_cap`` / ``pavement_roles``) so
#: the census and the engine's hard row family cannot drift; the literals
#: are the no-engine fallback for the bare-patch CLI only.
try:                                                    # pragma: no cover
    from auto_patch_v2.law import tables as _V2_PAVCAP_T
    _V2_PAVCAP_LAW = _V2_PAVCAP_T.load_default()
    PAVEMENT_ROAD_CAP = float(_V2_PAVCAP_T.pavement_fallback_cap(_V2_PAVCAP_LAW))
    _PAVCAP_ROLES = frozenset(_V2_PAVCAP_T.pavement_roles(_V2_PAVCAP_LAW))
    # spec §55 (2) 4 (Q-D): a welded pair across a declared knife is a
    # STEP — the ONE predicate the generator reads
    from auto_patch_v2.model.planar import (
        gap_parts_across_knife as _gap_parts_across_knife,
        is_gap_ref as _is_gap_ref)
except Exception:                                       # pragma: no cover
    def _gap_parts_across_knife(_a, _b) -> bool:
        return False

    def _is_gap_ref(_ref) -> bool:
        return False
    PAVEMENT_ROAD_CAP = 0.10        # = road_max_grade (RULINGS 2026-10-07b (2))
    _PAVCAP_ROLES = frozenset({
        "runway", "runway_crossing", "primary_parallel", "secondary_parallel",
        "stub", "cross_connector", "junction", "apron", "building",
        "service_road", "service_junction", "groundside_pavement",
        "parking_lot"})
#: "welded neighbours": two DIFFERENT pavement rings' vertices this close in
#: plan are one join — a step or cliff between them is a pavement pair the
#: road cap prices whether or not any family's row does (29ac: "a cliff
#: judged as if welded", an exit mouth, a corridor read as ground).
PAVCAP_WELD_M = 1.0


def _check_pavement_over_road_cap(ways, nodes, ll_to_m,
                                  late_unknown: Optional[set] = None,
                                  late_floor_m: float = 0.0,
                                  weld_nodes: Optional[dict] = None,
                                  terrace_joints_m: Optional[list] = None) -> List[Violation]:
    """RULINGS 2026-09-29ac: NO PAVEMENT OF ANY CLASS IS STEEPER THAN THE
    ROAD CAP.  Every pavement vertex pair — consecutive vertices of one
    pavement ring, and vertices of two different pavement rings within
    ``PAVCAP_WELD_M`` of each other (a shared node carrying two emitted
    levels included) — whose ``|dz|`` exceeds ``road_cap x run`` plus the
    pair's quantization envelope (``_pair_quant_noise_m``, the within-shape
    allowance) is one row.  Class caps LOWER than the road cap are the
    class families' business; this family prices only the fallback, so a
    row here is a pavement pair steeper than anything a vehicle is built to
    drive — whichever law priced it, or none.  REPORT (``cockpit =
    "grade"``); the engine holds it HARD (``constraints/pavement_cap.py``).
    Structure ramps are not pavement (their own ruled caps, ``_RAMP_ROLES``)
    and neither is a platform COLLAR (a 1:3 bank by ruling 28a (1)).  A
    pair across a DECLARED joint is allowed that joint's step, as the
    within-shape family allows it (owner RULINGS 2026-10-19l: the census
    exempts declared wall terraces; #2279: a landside kerb's wall).
    ``terrace_joints_m`` the declared joints (``_terrace_joints_to_m``)."""
    cap = PAVEMENT_ROAD_CAP
    pts: List[Tuple[float, float, float, str, "Way"]] = []
    out: List[Violation] = []
    seen: set = set()

    def _row(wa, na, za, pa, wb, nb, zb, pb, d):
        # RULINGS 2026-09-30l (1): a pair at zero plan distance is a weld
        # the emitter owns, not a grade — the engine copy
        # (``constraints/pavement_cap._mint``) skips it; so does this one
        # (``stacked_nodes`` prices the weld).
        if d <= SHARED_VERTEX_TOL_M:
            return
        # RULINGS 2026-09-30l (2): a declared pad|pad terrace is a STEP;
        # the step families' ``building_to_building`` exemption carries.
        if wa is not wb and _step_exemption_for(wa, wb):
            return
        # spec §55 (2) 4 (Q-D, owner RULINGS 2026-10-04u): two parts of one
        # gap piece across a declared KNIFE are a step, not a grade
        if wa is not wb and _gap_parts_across_knife(
                (getattr(wa, "tags", None) or {}).get("ref"),
                (getattr(wb, "tags", None) or {}).get("ref")):
            return
        # §34 (9) / 13e / 22h THE LIFT: a pair whose ways both carry
        # ``o4_grade_law_cap_lifted`` (a released pad road, a public road on
        # terrain steeper than the road cap) is priced at "whatever grade the
        # span requires" — the engine widened this very pair
        # (``constraints/public_road_release``, ``pad_road_reach``)
        if _lifted_cap_tag(wa) is not None and _lifted_cap_tag(wb) is not None:
            return
        noise = max(_pair_quant_noise_m(wa), _pair_quant_noise_m(wb))
        de = abs(za - zb)
        # spec §55 (15) rule B: two last-stage unknowns answer to the
        # WIDENED fallback, ``cap·d + floor`` (the generator's inequality)
        floor = late_floor_m if late_unknown and na in late_unknown \
            and nb in late_unknown else 0.0
        floor += _weld_give(weld_nodes, na, nb, d)
        if terrace_joints_m:
            floor += _terrace_step_allowance(terrace_joints_m, *pa[:2], *pb[:2])
        if de <= cap * d + noise + floor:
            return
        key = (min((na, za), (nb, zb)), max((na, za), (nb, zb)))
        if key in seen:
            return
        seen.add(key)
        dd = max(d, 0.01)
        g = 100.0 * de / dd
        v = Violation(grade_pct=g, excess_pct=g - 100.0 * cap, distance_m=d,
                      de_m=de, way_a=wa, way_b=wb, pt_a=pa, pt_b=pb,
                      elev_a=za, elev_b=zb, cap_pct=100.0 * cap)
        la, lo = nodes[na]
        lb, lob = nodes[nb]
        v.lat, v.lon = (la + lb) / 2.0, (lo + lob) / 2.0
        out.append(v)

    for w in ways:
        # the platform COLLAR wears its pad's role but IS a 1:3 bank
        # (unit-platform spec §1 (3), RULINGS 2026-09-28a (1)) — ground
        if law_role(w) not in _PAVCAP_ROLES or _is_platform_collar(w):
            continue
        ring = []
        for nid, z in zip(w.nids, w.elevs):
            if nid not in nodes or z is None:
                ring.append(None)
                continue
            p = ll_to_m(*nodes[nid])
            ring.append((nid, float(z), p))
        for a, b in zip(ring, ring[1:]):
            if a is None or b is None or a[0] == b[0]:
                continue
            d = math.hypot(a[2][0] - b[2][0], a[2][1] - b[2][1])
            _row(w, a[0], a[1], a[2], w, b[0], b[1], b[2], d)
        own: set = set()
        for r in ring:
            if r is not None and r[0] not in own:
                own.add(r[0])
                pts.append((r[2][0], r[2][1], r[1], r[0], w))
    # the welded neighbours: a coarse grid at the weld radius
    cell = PAVCAP_WELD_M
    grid: Dict[Tuple[int, int], list] = {}
    for i, (x, y, _z, _n, _w) in enumerate(pts):
        grid.setdefault((int(math.floor(x / cell)), int(math.floor(y / cell))), []).append(i)
    for i, (x, y, z, n, w) in enumerate(pts):
        cx, cy = int(math.floor(x / cell)), int(math.floor(y / cell))
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                for j in grid.get((gx, gy), ()):
                    if j <= i:
                        continue
                    x2, y2, z2, n2, w2 = pts[j]
                    if w2 is w:
                        continue
                    d = math.hypot(x - x2, y - y2)
                    if d > PAVCAP_WELD_M:
                        continue
                    _row(w, n, z, (x, y), w2, n2, z2, (x2, y2), d)
    return out

# ── §33 (6) THE PACK'S STRUCTURE OBJECTS ARE THE CUT GEOMETRY ────────────
#: The worst distance an emitted ring vertex may stand OUTSIDE its
#: object's wall line (spec §33 (6): "`object_cut_offset`: the worst
#: distance of an emitted ring vertex outside its object's wall line
#: (bar 0.5 m)").  A REPORTING bar, read from the spec, not a law key:
#: the law is "the cut is the object's", and this is how far the emitter's
#: own snap may carry a vertex off it.
OBJECT_CUT_OFFSET_M = 0.5
#: …and how far the emitted floor may stand off the AUTHORED floor plate
#: (spec §33 (6): bar 0.10 m).
OBJECT_CUT_DEPTH_M = 0.10
#: The ROLE-LESS feature classes an object cut's own geometry wears
#: beside its ramp faces: the corridor RIM (``structure_rim``, ref
#: ``tunnel_wall``).  A role literal, flagged for ``blast.py``.
_OBJECT_CUT_RIM_CLASSES = frozenset({"structure_rim"})


def _object_cut_regions(object_cuts_ll, ll_to_m):
    """``(id, outline polygon in metres, authored floor, refs)`` per
    published object cut.  The outline is the OBJECT'S OWN wall line
    (``pipeline/publication.object_cuts``), never re-derived here — one
    witness, two instruments (the ``shore_edges`` precedent)."""
    from shapely.geometry import Polygon
    out = []
    for rec in (object_cuts_ll or []):
        ring = [ll_to_m(float(la), float(lo)) for la, lo in (rec.get("outline_ll") or [])]
        if len(ring) < 3:
            continue
        try:
            g = Polygon(ring)
            if not g.is_valid:
                g = g.buffer(0)
        except Exception:                                 # pragma: no cover
            continue
        if g.is_empty:
            continue
        refs = set(rec.get("ramp_refs") or ())
        if rec.get("wall_ref"):
            refs.add(str(rec["wall_ref"]))
        out.append((str(rec.get("id") or ""), g, rec.get("floor_m"), refs))
    return out


def _object_cut_mouth_zones(object_cuts_ll, ll_to_m) -> dict:
    """``{cut id: polygon in metres}``: each published object cut's MOUTH
    ZONE (``mouth_zone_ll``), out of ``object_cut_offset``'s scope (owner
    2026-11-27T04:08Z; ``verify/keepout._mouth_zones`` is the census's
    twin)."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    out = {}
    for rec in (object_cuts_ll or []):
        parts = [Polygon([ll_to_m(float(la), float(lo)) for la, lo in ring])
                 for ring in (rec.get("mouth_zone_ll") or ()) if len(ring) >= 3]
        parts = [g if g.is_valid else g.buffer(0) for g in parts]
        if parts:
            out[str(rec.get("id") or "")] = unary_union(parts)
    return out


def _check_object_cut_offset(object_cuts_ll, ways, feature_ways, nodes,
                             ll_to_m) -> List[Violation]:
    """§33 (6) THE CUT NEVER LEAVES ITS OBJECT — the ``object_cut_offset``
    family (owner RULINGS 2026-09-15e/15g; spec §33 (6)).

    Where the pack authored the trench (a shell and its flush hard cover),
    "the cut's PLAN, DEPTH, COVERED EXTENT and STATIONS derive from the
    object".  This is the reading of the PLAN half: a vertex of a ramp or
    rim face that STANDS PARTLY INSIDE the object's wall line, standing
    outside it.  Measured at VHHH before §33 (6): 25 of the 42 vertices of
    ramp way -11078 and 10 of way -10711's 20 stood outside
    ``tunnel5_done.obj``, the worst 76.25 m away, because the corridor was
    the OSM bore's and the object was read as a basin.

    THE SELECTION IS BY OVERLAP, not by ref: the emitted ramp face's
    ``ref`` is its ROLE (``tunnel_ramp``), the same string for every
    corridor in the patch, so a ref join would price every ramp of the
    airport against every object.  A face with at least one vertex inside
    the wall line is THAT object's cut; a face wholly outside is another
    corridor's and is not read here.

    A vertex within the census's own weld tolerance of the outline's edge
    is ON it (the same line ``ramp_in_road`` draws), and the spec's 0.5 m
    bar is the emitter's own snap.

    CRITICAL and a PRESENCE family: a trench outside the walls the author
    drew is wrong whatever its elevation."""
    from shapely.geometry import Point
    regions = _object_cut_regions(object_cuts_ll, ll_to_m)
    if not regions:
        return []
    tol = max(SHARED_VERTEX_TOL_M, OBJECT_CUT_OFFSET_M)
    zones = _object_cut_mouth_zones(object_cuts_ll, ll_to_m)
    out: List[Violation] = []
    for w in list(ways) + list(feature_ways):
        role = law_role(w) or str(getattr(w, "tags", {}).get("o4_feature", "") or "")
        if role not in _RAMP_ROLES and role not in _OBJECT_CUT_RIM_CLASSES:
            continue
        pts = [(nid, nodes[nid]) for nid in dict.fromkeys(w.nids) if nid in nodes]
        if not pts:
            continue
        P = [(nid, Point(ll_to_m(la, lo))) for nid, (la, lo) in pts]
        for cid, g, _floor, _refs in regions:
            if not any(g.contains(p) for _n, p in P):
                continue                      # another corridor's face
            zone = zones.get(cid)
            for nid, p in P:
                if g.contains(p) or (zone is not None and zone.distance(p) <= tol):
                    continue
                d = p.distance(g)
                if d <= tol:
                    continue
                lat, lon = nodes[nid]
                v = Violation(grade_pct=0.0, excess_pct=0.0, distance_m=d, de_m=d,
                              way_a=w, way_b=w, pt_a=(0.0, 0.0), pt_b=(0.0, 0.0),
                              elev_a=0.0, elev_b=0.0)
                v.lat, v.lon = lat, lon
                out.append(v)
            break
    return out


def _check_object_cut_depth(object_cuts_ll, ways, nodes, ll_to_m) -> List[Violation]:
    """§33 (6) THE DEPTH IS AUTHORED — the ``object_cut_depth`` family.

    "The FLOOR PLATE's level in the seated frame is the floor (the depth
    is AUTHORED — it overrides ``mouth_depth_m``, which is the law for
    UNAUTHORED bores only)."  The emitted floor INSIDE an object cut — the
    lowest ramp vertex standing in its wall line — against the floor the
    OBJECT states, published as ``object_cuts[].floor_m``.  Measured at
    VHHH before §33 (6): the owner's site read 2.23 against the authored
    1.31, 0.92 m too shallow, because the bore law's ``mouth_depth_m`` 5.10
    was subtracted from the DEM instead.

    One row per cut that misses the spec's 0.10 m bar, at the offending
    vertex.  A cut with no emitted ramp vertex inside it prices nothing —
    absence is the §29 / §34 (12) gates' business, not this family's."""
    from shapely.geometry import Point
    regions = _object_cut_regions(object_cuts_ll, ll_to_m)
    if not regions:
        return []
    out: List[Violation] = []
    for _cid, g, floor, _refs in regions:
        if floor is None:
            continue
        best = None
        for w in ways:
            if law_role(w) not in _RAMP_ROLES:
                continue
            for nid, z in zip(w.nids, w.elevs):
                if z is None or nid not in nodes:
                    continue
                if not g.contains(Point(ll_to_m(*nodes[nid]))):
                    continue
                if best is None or z < best[0]:
                    best = (float(z), nid, w)
        if best is None:
            continue
        de = abs(best[0] - float(floor))
        if de <= OBJECT_CUT_DEPTH_M:
            continue
        lat, lon = nodes[best[1]]
        v = Violation(grade_pct=0.0, excess_pct=0.0, distance_m=de, de_m=de,
                      way_a=best[2], way_b=best[2], pt_a=(0.0, 0.0), pt_b=(0.0, 0.0),
                      elev_a=float(best[0]), elev_b=float(floor))
        v.lat, v.lon = lat, lon
        out.append(v)
    return out


#: §34 (5) (b) THE COVERED EXTENT OF AN UNDERPASS INCLUDES THE TAXIWAY'S
#: STRIP (Fable 2026-09-15; RULINGS 2026-09-15h): the AIRCRAFT-pavement
#: families whose graded STRIP a structure ramp may not stand in.  The
#: apron is NOT here and neither is any groundside role: ``planar/zones``
#: builds a zone band around the RUNWAY and TAXI families and nothing
#: else, so nothing else declares a strip.  NOTE (blast role-literal
#: hazard): renaming a role VALUE in the v2 role register silently empties
#: this set, exactly as for ``_ZONE_ON_PAVEMENT_ROLES``.
_RAMP_IN_STRIP_RUNWAY_ROLES = frozenset({"runway", "runway_crossing"})
_RAMP_IN_STRIP_TAXI_ROLES = frozenset({
    "primary_parallel", "secondary_parallel", "stub", "cross_connector",
    "junction",
})

#: The zone-2 reach from the pavement edge by class — ``zones.toml
#: adjacent_ground.*half_width_m`` through v2's ``tables.zone_edge_offset_m``
#: (the taxiway strip is a CENTRELINE figure, RULINGS 2026-10-15l (1); spec
#: regulation-conformance §2.A A-13), read from the LAW under the run's
#: active ruleset so the census and the engine cannot drift; the literals
#: are the no-engine fallback for the bare CLI only (ICAO edge offsets).
try:                                                    # pragma: no cover
    from auto_patch_v2.law import Law as _V2_STRIP_LAWCLS
    from auto_patch_v2.law import tables as _V2_STRIP_T
    _V2_STRIP_LAWS: dict = {}

    def _strip_law():
        key = str(_ACTIVE_RULESET or _DEFAULT_RULESET).lower()
        if key not in _V2_STRIP_LAWS:
            _V2_STRIP_LAWS[key] = _V2_STRIP_LAWCLS.load(ruleset=key)
        return _V2_STRIP_LAWS[key]

    _STRIP_LIP_M = float(_V2_STRIP_T.load_default().tables.zones.adjacent_ground.lip_width_m)

    def _strip_half_width_m(role: str, code_number, code_letter, status=0) -> float:
        if role in _RAMP_IN_STRIP_RUNWAY_ROLES:
            key = "runway"
        elif role in _RAMP_IN_STRIP_TAXI_ROLES:
            key = "junction"
        else:
            return 0.0
        hw = _V2_STRIP_T.zone_edge_offset_m(_strip_law(), key,
                                            code_number, code_letter, status=status)
        return float(hw) if hw and hw > 0.0 else _STRIP_LIP_M
except Exception:                                       # pragma: no cover
    _STRIP_LIP_M = 3.0
    _STRIP_TAXI_M = {"A": 6.5, "B": 5.75, "C": 5.0, "D": 9.5,
                     "E": 7.5, "F": 9.5}
    _STRIP_RUNWAY_M = {1: 30.0, 2: 40.0, 3: 75.0, 4: 75.0}

    def _strip_half_width_m(role: str, code_number, code_letter, status=0) -> float:
        if role in _RAMP_IN_STRIP_RUNWAY_ROLES:
            return _STRIP_RUNWAY_M.get(code_number, 75.0)
        if role in _RAMP_IN_STRIP_TAXI_ROLES:
            return _STRIP_TAXI_M.get(str(code_letter or "").upper(), 5.0)
        return 0.0


def _check_ramp_in_strip(ways, nodes, ll_to_m,
                         face_holes_m: Optional[dict] = None,
                         object_cuts_ll: Optional[list] = None,
                         portal_cuts_ll: Optional[list] = None) -> List[Violation]:
    """§34 (5) (b) NO STRUCTURE RAMP INSIDE THE STRIP OF THE WAY IT PASSES
    UNDER (Fable 2026-09-15; RULINGS 2026-09-15h; owner 15e item 7).

    The covered extent of an underpass beneath a taxiway or runway spans
    the pavement AND its graded strip: the mouth opens beyond the strip,
    the ramp descends outside it, and the rim between is the strip's own
    surface.  This is the reading of that — a vertex of a RAMP face
    (``_RAMP_ROLES``, the same law-read set ``ramp_in_road`` prices)
    standing inside, or welded to, the strip region of a runway- or
    taxi-family face: the pavement's own solid grown by its class's
    zone-2 half width (``zones.toml``, one derivation with
    ``planar/zones.zone_regions`` and with
    ``planar/structure_underpass.strip_half_width_m``).

    CRITICAL, and a PRESENCE family (``cockpit = "keepout"``) like
    ``ramp_in_road``: one trench vertex inside the strip is the whole
    defect whatever its elevation — the strip is the ground an aircraft
    leaving the pavement runs out onto, and a 5 m trench face in it is
    the owner's "hole in the taxiway" (LEMD 40.4611623,-3.5444804:
    ramp face 961 at 15.5 m from a kerb whose code-E strip is 19.0 m,
    a 5.42 m unbanked drop, and the airport's worst CRITICAL VISUAL row).

    A vertex WELDED to the strip's outer edge is OUTSIDE it: the ramp
    beginning exactly where the strip ends is what the law asks for, and
    the line is the census's own weld tolerance (``SHARED_VERTEX_TOL_M``),
    never a proximity semantic invented here.

    THE FRAME IS THE SOLID AND THE REGION IS THE BAND, and both halves
    were MEASURED, not chosen.  Read ring-blind and disc-shaped (the
    pavement's buffer, holes ignored) the first arm reported 52 rows at
    LEMD, every one of them inside ``cross_connector:pav61``'s own
    144,429 m² HOLE — a road tunnel in a void the taxiway merely encloses,
    up to **220 m** from any kerb, which is not a graded strip by any
    reading.  The face's sidecar HOLES are therefore applied (the
    ``zone_on_pavement`` frame, :func:`_zone_on_pavement_area`) and the
    pavement's own SOLID is subtracted: the region is exactly the band
    ``planar/zones`` grades, so ``de_m`` can never exceed the class's own
    half width.
    """
    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union
    solids, bands = [], []
    for w in ways:
        role = law_role(w)
        hw = _strip_half_width_m(role, _code_number_of(w), _code_letter_of(w),
                                 _published_status_of(_ACTIVE_RUNWAY_AXES, w.ref))
        if hw <= 0.0:
            continue
        pts = [ll_to_m(*nodes[n]) for n in w.nids if n in nodes]
        if len(pts) < 4:
            continue
        holes = (face_holes_m or {}).get(str(w.tags.get("shapeID"))) or []
        try:
            g = Polygon(pts, [h for h in holes if len(h) >= 4])
            if not g.is_valid:
                g = g.buffer(0)
            band = g.buffer(hw, join_style="mitre", mitre_limit=2.0).difference(g)
        except Exception:                                 # pragma: no cover
            continue
        if not g.is_empty:
            solids.append(g)
        if not band.is_empty:
            bands.append((band, w))
    if not bands:
        return []
    # a band the PAVEMENT itself covers is that pavement's, never a strip
    # (the senior-claim order ``planar/zones`` already applies)
    try:
        pav_u = unary_union(solids)
        bands = [(b.difference(pav_u), w) for b, w in bands]
        bands = [(b, w) for b, w in bands if not b.is_empty]
    except Exception:                                     # pragma: no cover
        pass
    if not bands:
        return []
    # #946 (owner 2026-10-19 "Yes"): where the surface RIDES AN OBJECT DECK
    # over a trench (a published object cut — §33 (6) B AMENDED (3) (c)),
    # the strip there is the object's deck, not ground: a ramp vertex
    # inside the object's own wall line is exempt
    decked = [g for _i, g, _f, _r in _object_cut_regions(object_cuts_ll, ll_to_m)]
    # RULINGS 2026-10-26k: a pack portal's cut may stand in a RUNWAY strip
    portal = _portal_cut_regions(portal_cuts_ll, ll_to_m)
    out: List[Violation] = []
    for w in ways:
        if law_role(w) not in _RAMP_ROLES:
            continue
        for nid in dict.fromkeys(w.nids):
            if nid not in nodes:
                continue
            lat, lon = nodes[nid]
            p = Point(ll_to_m(lat, lon))
            if any(d.distance(p) <= SHARED_VERTEX_TOL_M for d in decked):
                continue
            in_portal = any(d.distance(p) <= SHARED_VERTEX_TOL_M for d in portal)
            for g, pw in bands:
                if not g.contains(p):
                    continue
                if in_portal and law_role(pw) in _PORTAL_STRIP_ROLES:
                    continue
                depth = min((p.distance(part.exterior)
                             for part in getattr(g, "geoms", [g])
                             if part.geom_type == "Polygon"
                             and part.covers(p)), default=0.0)
                if depth <= SHARED_VERTEX_TOL_M:
                    continue
                v = Violation(
                    grade_pct=0.0, excess_pct=0.0, distance_m=depth,
                    de_m=depth, way_a=w, way_b=pw,
                    pt_a=(0.0, 0.0), pt_b=(0.0, 0.0), elev_a=0.0, elev_b=0.0)
                v.lat, v.lon = lat, lon
                out.append(v)
                break
    return out


def _code_number_of(w):
    try:
        return int(str(w.tags.get("code_number")).strip())
    except (TypeError, ValueError):
        return None


def _code_letter_of(w):
    c = w.tags.get("code_letter")
    return str(c).strip().upper() if c else None


#: §39 (2): the DEGENERATE FLOOR - a gap under this is unmeshable
#: whatever its neighbourhood (owner RULINGS 2026-09-13bu's own bar,
#: "constrained segments under 10 mm 28 -> 0"); one over it is ordinary
#: layout, adjudicated HAIRLINE_ABOVE_FLOOR_OUT_OF_SCOPE.  The same
#: number the mesh pre-flight runs at
#: (``O4_Mesh_Utils.HAIRLINE_DEGENERATE_M``): an assumption and a
#: REPORTING threshold, never a law.
HAIRLINE_DEGENERATE_M = 0.010
#: §39 (2): a vertex closer than this to a foreign edge IS ON it.  The
#: emitted identity is 11 decimal places of a degree, so rounding a
#: point that lies exactly on a line to the coordinates the patch
#: writes leaves it up to half a quantum off — 0.5e-11 deg, 0.6 um.
#: A vertex the 11-dp identity join cannot distinguish from a point OF
#: the edge is not laid BESIDE it, which is what §39 forbids, and the
#: mesh (whose own ``.node`` writes 9 decimals, a 0.11 mm grid) cannot
#: see the difference either.  Two quanta, so both axes fit.  It hides
#: none of the four measured sites: the nearest is VMMC at 0.0124 mm,
#: eleven times this.
HAIRLINE_ON_EDGE_M = 2.0 * _M_PER_DEG_LAT * 1.0e-11


def _hairline_segments(nodes, ways, feature_ways) -> List[Tuple[
        Tuple[float, float], Tuple[float, float], Way]]:
    """Every EMITTED constrained edge of the patch, with the way it came
    from: the pavement rings AND the role-less feature ways (a bank foot,
    a rim, a hole ring, a crown spine) — the mesh constrains all of them
    alike, so a census that walked ``ways`` alone would have missed the
    LEMD bank foot that made the defect and the VMMC one that made the
    two "cliffs"."""
    out = []
    for w in list(ways) + list(feature_ways):
        pts = [nodes[n] for n in w.nids if n in nodes]
        for i in range(len(pts) - 1):
            if pts[i] != pts[i + 1]:
                out.append((pts[i], pts[i + 1], w))
    return out


#: THE IDENTITY'S DECIMALS the hairline spacing's slack is read at — the
#: law's ``emit.identity.coordinate_dp`` (the frame's own identity).
_HAIRLINE_IDENTITY_DP = 11


def _check_hairline_pair(shore_edges_ll, nodes, ways, feature_ways,
                         spacing_m: float, wall_lines=None,
                         exempt: Optional[dict] = None) -> List[Violation]:
    """§39 (2) NO EDGE BESIDE ANOTHER — the ``hairline_pair`` family,
    ANGLE-FREE and VERTEX-SUBJECT (owner RULINGS 2026-09-13bk, amended
    13bt (1') and 13bu (i)).

    THE SUBJECT IS THE VERTEX.  Three readings, one family:

    * ``shore`` / ``ring`` — an emitted vertex within ``spacing_m`` of a
      FOREIGN constrained edge it does not lie ON (an endpoint at the 11-dp
      identity join).  This is LEMD's class (a ring vertex 0.0594 mm from
      the water edge) AND VMMC's (13bt): the bank legs ``a -> m -> b``
      share BOTH endpoints with the OSM sea chord ``a -> b``, so every
      edge-pair reading skipped them — the MID VERTEX is what is beside
      the chord, and this reads it.
    * ``short`` — an emitted segment shorter than ``spacing_m``.  KCLT
      (13bu): the two constrained water slivers that carried 481,602 and
      723,015 triangles stood at 29.08 and 89.20 degrees, so the withdrawn
      5-degree parallel gate could never have seen them; their own LENGTH
      is the predicate.
    * ``node`` — an emitted vertex within ``spacing_m`` of a foreign
      VERTEX without being it.  Water is a datum and already carries the
      vertex: standing 0.011-0.063 mm off it (VMMC: 26 of 48 foot nodes)
      misses the identity join by 10-60x and mints a duplicate.

    A vertex beside a foreign edge of ANOTHER LEVEL OF ITS OWN UNIT
    (:func:`same_unit_levels`) reads no row from that edge; a vertex with
    no other foreign edge within the spacing is counted in ``exempt`` as
    ``base_plane_step`` (RULINGS 2026-12-04l, extending 12-04j).

    THE FOREIGN POPULATION is the WATER, published by the emitter as the
    ``shore_edges`` sidecar key — the same witness the shore weld ran
    against, so the instrument and the law never read two waters (the
    census-wrapper lesson) — plus every OTHER emitted way.  A patch with
    no key prices only against the patch's own ways.

    WHY IT IS CRITICAL UNCONDITIONALLY: it is a LOAD-TIME and a TEXTURE
    defect, not a height.  Triangle4XP must recover both features and
    fills the wedge between them with a Steiner cascade — LEMD 2,301,676
    triangles under 0.1 m^2 (73 % of the tile, X-Plane stalled), KCLT
    1,232,247, VMMC 376,041, SPLP 23,994.  No metres of height are wrong.
    """
    spacing = float(spacing_m)
    if spacing <= 0.0:
        return []
    segs = _hairline_segments(nodes, ways, feature_ways)
    if not segs:
        return []
    # THE ENGINE'S METRIC (issue #1278, owner RULINGS 2026-10-23a): the
    # spacing is the planar map's 0.5 m lattice, read in the airport's
    # transverse-Mercator frame, less the identity's own rounding — the
    # emit merge's own reading.  The cos(lat) frame is ~0.3 % short and
    # read every one-cell lattice segment as a 0.4985 m "short".
    from auto_patch_v2.model.frame import identity_slack_m
    from auto_patch_v2.verify.frame import metric_points
    spacing -= identity_slack_m(_HAIRLINE_IDENTITY_DP)
    pts = {p for a, b, _w in segs for p in (a, b)}
    for e in (shore_edges_ll or []):
        try:
            pts.add((float(e[0]), float(e[1])))
            pts.add((float(e[2]), float(e[3])))
        except (TypeError, ValueError, IndexError):
            continue
    pts_l = list(pts)
    lat0, lon0 = segs[0][0]
    mxy = dict(zip(pts_l, ((x, y) for x, y in
                           metric_points(lat0, lon0, pts_l)), strict=True))

    def xy(p):
        return mxy[p]

    foreign: List[Tuple[Tuple[float, float], Tuple[float, float],
                        Optional[Way]]] = []
    for e in (shore_edges_ll or []):
        try:
            a, b = (float(e[0]), float(e[1])), (float(e[2]), float(e[3]))
        except (TypeError, ValueError, IndexError):
            continue
        if a != b:
            foreign.append((a, b, None))
    foreign.extend(segs)          # another way's ring is foreign to this one

    cell = max(8.0, 16.0 * spacing)
    grid: Dict[Tuple[int, int], List[int]] = {}
    fxy = []
    for i, (a, b, _w) in enumerate(foreign):
        pa, pb = xy(a), xy(b)
        fxy.append((pa, pb))
        for cx in range(int(min(pa[0], pb[0]) // cell), int(max(pa[0], pb[0]) // cell) + 1):
            for cy in range(int(min(pa[1], pb[1]) // cell), int(max(pa[1], pb[1]) // cell) + 1):
                grid.setdefault((cx, cy), []).append(i)

    def d_pt_seg(p, a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        L = dx * dx + dy * dy
        t = 0.0 if L <= 0.0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L))
        return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))

    def _row(way_a, way_b, lat, lon, gap, reading) -> Violation:
        v = Violation(
            grade_pct=0.0, excess_pct=0.0, distance_m=gap,
            de_m=spacing - gap, way_a=way_a, way_b=way_b,
            pt_a=(0.0, 0.0), pt_b=(0.0, 0.0), elev_a=0.0, elev_b=0.0)
        v.lat, v.lon = lat, lon
        v.reading = reading
        return v

    out: List[Violation] = []
    drops = _fam_wall_face.drop_rings(wall_lines, nodes, ways, feature_ways)
    # (1)/(2) THE VERTEX against every foreign edge, and against its own
    # endpoints — one pass, worst foreign feature per vertex
    vertex_of: Dict[Tuple[float, float], Way] = {}
    for a, b, w in segs:
        vertex_of.setdefault(a, w)
        vertex_of.setdefault(b, w)
    for p, w in vertex_of.items():
        q = xy(p)
        cx, cy = int(q[0] // cell), int(q[1] // cell)
        best, same = None, False
        for ax in (cx - 1, cx, cx + 1):
            for ay in (cy - 1, cy, cy + 1):
                for i in grid.get((ax, ay), ()):
                    fa, fb, fw = foreign[i]
                    if fw is w or p == fa or p == fb:
                        continue          # its OWN way, or it IS the vertex
                    if _fam_wall_face.one_drop(drops, p, fa, fb):
                        continue          # the two ends of one wall's drop (#2356)
                    pa, pb = fxy[i]
                    gap = d_pt_seg(q, pa, pb)
                    if gap > spacing:
                        continue
                    if fw is not None and same_unit_levels(w, fw):
                        same = True       # one unit's own levels (12-04l)
                        continue
                    if best is None or gap < best[0]:
                        best = (gap, fw)
        if best is None:
            if same and exempt is not None:
                exempt["base_plane_step"] = exempt.get("base_plane_step", 0) + 1
            continue
        out.append(_row(w, best[1] if best[1] is not None else w,
                        p[0], p[1], best[0],
                        "shore" if best[1] is None else "ring"))
    # (3) AN EMITTED SEGMENT SHORTER THAN THE SPACING (13bu)
    for a, b, w in segs:
        pa, pb = xy(a), xy(b)
        length = math.hypot(pb[0] - pa[0], pb[1] - pa[1])
        if length < spacing and not _fam_wall_face.one_drop(drops, a, b):
            out.append(_row(w, w, a[0], a[1], length, "short"))
    # THE ADJUDICATION (instruments report, the law adjudicates): a row
    # above the DEGENERATE FLOOR is ordinary layout - measured, printed,
    # counted in the family, and out of the acceptance count.  A row
    # BESIDE THE OUTER BOUNDARY stands whatever its gap (13an's -Y
    # clause), but a patch census cannot see the tile border: that
    # clause lives in the mesh pre-flight, which reads the .poly.
    for v in out:
        if v.distance_m >= HAIRLINE_DEGENERATE_M:
            v.out_of_scope = HAIRLINE_ABOVE_FLOOR_OUT_OF_SCOPE
        elif v.reading != "short" and v.distance_m <= HAIRLINE_ON_EDGE_M:
            # ON the edge, not beside it — a shared point, which the mesher
            # splits the foreign segment at, cleanly.  §39 (1)'s own
            # projection branch produces exactly these (KCLT round 2:
            # 0.2-0.4 um) and LEMD's five survivors read exactly 0.000 m.
            v.out_of_scope = HAIRLINE_ON_EDGE_OUT_OF_SCOPE
    out.sort(key=lambda r: r.distance_m)
    return out


# ── THE END-AROUND TAXIWAY CEILING, VALIDATOR HALF (owner RULINGS
# 2026-09-13j item 2, ruled 13q item 2; spec design-surface-spec §36) ──
# THE ONE READER: the accepted RECTS arrive through the ``eat_rects``
# sidecar key exactly as the joints arrive through ``terrace_joints`` and
# the basins through ``basin_facilities`` — so the solve and the census
# read ONE declaration of where an end-around taxiway is and what the
# regulation put it at.  Recognition is NOT re-derived here: it needs the
# apt.dat route network and the runway ends, which no patch carries, and
# a second spelling of it would be the census-wrapper defect.  A patch
# with no key (v1's own output, or a v2 patch predating §36) reads
# ``None`` and this family reports nothing, exactly as before.

from check_grade_lib.families.eat_ceiling import (  # noqa: E402,F401,I001
    _check_eat_ceiling,
    _EAT_CEILING_TOL_M,
)
from check_grade_lib.families import eat_ceiling as _fam_eat_ceiling  # noqa: E402,I001


# ── THE FAN-RAMP LAW, VALIDATOR HALF (owner RULINGS 21f0980) ────────
# THE ONE READER: the zones arrive through the ``fan_ramp_zones`` sidecar
# key, exactly as the joints arrive through ``terrace_joints`` — so the
# solve and the census read ONE declaration of where the ramp is.  The
# named precedent for why this matters is in this repo's own CLAUDE.md:
# a private census wrapper that dropped ``terrace_joints_ll`` reported
# lawful declared terraces as violations.  A patch predating the law has
# no key, reads ``None``, and is judged exactly as before.

def _fan_ramp_zones_to_m(fan_ramp_zones_ll, ll_to_m):
    """``[(polygon, cap, bounds, prepared)]`` from the sidecar rows.

    Prepared + bbox-indexed for the same reason the solver's side is:
    the within-shape check asks per PAIR, and a raw shapely predicate
    per pair per zone does not finish at a real airport."""
    out = []
    for row in (fan_ramp_zones_ll or []):
        ring = row.get("ring_ll") if isinstance(row, dict) else None
        if not ring or len(ring) < 3:
            continue
        pts = [ll_to_m(la, lo) for (la, lo) in ring]
        try:
            from shapely.geometry import Polygon as _Poly
            poly = _Poly(pts)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if poly.is_empty:
                continue
        except Exception:
            continue
        try:
            from shapely.prepared import prep
            pre = prep(poly)
        except Exception:
            pre = None
        out.append((poly, float(row.get("cap") or 0.0), poly.bounds, pre))
    return out


def _disconnected_rings_to_m(disconnected_rings_ll, ll_to_m):
    """``[(polygon, bounds, prepared)]`` from the ``disconnected_rings``
    sidecar key — the rings the SOLVE could not couple to the network.

    Same shape and the same prepared/bbox indexing as the fan-ramp reader
    next door, for the same reason: the question is asked per ROW at a
    real airport.
    """
    out = []
    for ring in (disconnected_rings_ll or []):
        if not ring or len(ring) < 3:
            continue
        pts = [ll_to_m(la, lo) for (la, lo) in ring]
        try:
            from shapely.geometry import Polygon as _Poly
            poly = _Poly(pts)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if poly.is_empty:
                continue
        except Exception:
            continue
        try:
            from shapely.prepared import prep
            pre = prep(poly)
        except Exception:
            pre = None
        out.append((poly, poly.bounds, pre))
    return out


#: How far outside a declared disconnected ring a row's endpoint may sit
#: and still belong to it.  A ring vertex is emitted at millimetre
#: precision and a step row's projected point lands ON the edge, so the
#: predicate needs a hair of slack — not a proximity join (the 11.6 %
#: wrong-object lesson): this is containment with an emit-noise margin.
DISCONNECTED_RING_TOL_M = 0.25


def _in_disconnected_ring(rings_m, x, y) -> bool:
    if not rings_m:
        return False
    for (poly, bb, pre) in rings_m:
        if (x < bb[0] - DISCONNECTED_RING_TOL_M
                or x > bb[2] + DISCONNECTED_RING_TOL_M
                or y < bb[1] - DISCONNECTED_RING_TOL_M
                or y > bb[3] + DISCONNECTED_RING_TOL_M):
            continue
        try:
            from shapely.geometry import Point as _Pt
            p = _Pt(x, y)
            if (pre or poly).covers(p):
                return True
            if poly.distance(p) <= DISCONNECTED_RING_TOL_M:
                return True
        except Exception:
            continue
    return False


def _mark_disconnected(pair_rows, step_rows, rings_m) -> int:
    """Stamp ``out_of_scope='disconnected_ring'`` on every row BOTH of
    whose points lie in a declared disconnected ring.

    BOTH points, deliberately.  A row with one end on unsolved geometry
    and the other on the solved network is a statement about the coupling
    — if the two really are that close, the ring was not disconnected —
    so it stays in the acceptance count and is visible as the defect it
    would be.  Returns how many rows were marked.
    """
    n = 0
    for r in pair_rows:
        if (_in_disconnected_ring(rings_m, *r.pt_a)
                and _in_disconnected_ring(rings_m, *r.pt_b)):
            r.out_of_scope = "disconnected_ring"
            n += 1
    for s in step_rows:
        if (_in_disconnected_ring(rings_m, *s.vert_pt)
                and _in_disconnected_ring(rings_m, *s.proj_pt)):
            s.out_of_scope = "disconnected_ring"
            n += 1
    return n


def _fan_ramp_pair_cap(fan_ramp_zones_m, xa, ya, xb, yb):
    """The zone cap for a pair wholly inside ONE zone, else ``None``.

    BOTH ends AND the chord: a pair that leaves the zone touches an
    aircraft-movement surface, and those hold the strict apron cap
    always.  This is ``FanRampPlan.pair_cap``'s predicate verbatim — the
    lockstep is that the two ask the same question of the same geometry.
    """
    if not fan_ramp_zones_m:
        return None
    try:
        from shapely.geometry import LineString as _LS
        chord = _LS([(xa, ya), (xb, yb)])
    except Exception:
        return None
    lo_x, hi_x = (xa, xb) if xa <= xb else (xb, xa)
    lo_y, hi_y = (ya, yb) if ya <= yb else (yb, ya)
    best = None
    for (poly, cap, bb, pre) in fan_ramp_zones_m:
        # bbox prefilter: a chord whose own box leaves the zone's box
        # cannot be covered by it, and that rejects almost every pair
        # for the cost of four comparisons.
        if lo_x < bb[0] or hi_x > bb[2] or lo_y < bb[1] or hi_y > bb[3]:
            continue
        if best is not None and cap <= best:
            continue
        try:
            if (pre or poly).covers(chord):
                best = cap
        except Exception:
            continue
    return best


def _check_terrace_joint_crosses_route(terrace_joints_m, routes_ll,
                                       taxi_axes,
                                       carried_flags=None
                                       ) -> List[Violation]:
    """§5(b)/(c): a declared joint intersecting a taxi ROUTE is an ERROR.

    The population is the sidecar's own ``routes_exact`` chains, converted
    to metres by the caller (``taxi_axes`` carries the same polylines with
    their per-segment caps, and every route ordinal indexes into it).  Cap
    ZERO — this is inadmissible geometry, not an over-cap grade, so the
    reported ``de_m`` carries nothing but the fact of the crossing.  A
    SERVICE axis (slot 5, ``is_service``) is not a taxi route: a joint
    across a service road is the owner's ruled separator (RULINGS
    2026-09-08k: "only separated by narrow mouths / service roads") and
    prices nothing here (lane v2shapes; before this the flag was never
    read and every road joint read as a severed route)."""
    if not terrace_joints_m or not taxi_axes:
        return []
    out: List[Violation] = []
    for j, (pts, step) in enumerate(terrace_joints_m):
        for entry in taxi_axes:
            if len(entry) > 4 and bool(entry[4]):
                continue                     # a service road: the lawful separator (08k)
            poly = entry[0]
            for a in range(len(poly) - 1):
                hit = False
                for k in range(len(pts) - 1):
                    if _segments_cross(pts[k], pts[k + 1],
                                       poly[a], poly[a + 1]):
                        # AMENDMENT 3: a below-grade trench wall under
                        # ground a pad/shell CARRIES is not on the
                        # movement surface — the route rides the shell
                        # above it, so it severs nothing.  The same wall
                        # crossing a route on OPEN ground still prices.
                        if _joint_segment_carried(carried_flags, j, k):
                            continue
                        hit = True
                        break
                if not hit:
                    continue
                out.append(Violation(
                    grade_pct=100.0, excess_pct=100.0,
                    distance_m=0.0, de_m=step,
                    way_a=_TERRACE_JOINT_WAY, way_b=_TERRACE_ROUTE_WAY,
                    pt_a=pts[0], pt_b=poly[a],
                    elev_a=0.0, elev_b=0.0))
                break
    return out


def _check_terrace_joint_in_runway_strip(terrace_joints_m, ways, nodes,
                                         ll_to_m,
                                         carried_flags=None,
                                         exempt=None
                                         ) -> List[Violation]:
    """§5(d): a declared joint inside the runway-strip footprint is an
    ERROR — walls at runway edges are NEVER lawful (owner 2026-08-01), and
    a joint is a wall by construction.  ``exempt`` (index-aligned,
    :func:`_terrace_joint_strip_exempt`) names the walls ruled lawful in
    the strip (19i: a band's wall against a road below it)."""
    if not terrace_joints_m:
        return []
    rings = _runway_strip_keepout_rings(ways, nodes, ll_to_m)
    if not rings:
        return []
    out: List[Violation] = []
    for j, (pts, step) in enumerate(terrace_joints_m):
        if exempt and j < len(exempt) and exempt[j]:
            continue
        for i, (px, py) in enumerate(pts):
            if not any(_point_in_rect_ring(px, py, r, _WALL_STRIP_MARGIN_M)
                       for r in rings):
                continue
            # AMENDMENT 3, the same conditional: a wall point under
            # carried ground is not a wall AT the runway edge.
            if (carried_flags and j < len(carried_flags)
                    and i < len(carried_flags[j]) and carried_flags[j][i]):
                continue
            out.append(Violation(
                grade_pct=100.0, excess_pct=100.0,
                distance_m=0.0, de_m=step,
                way_a=_TERRACE_JOINT_WAY, way_b=_TERRACE_STRIP_WAY,
                pt_a=(px, py), pt_b=(px, py),
                elev_a=0.0, elev_b=0.0))
            break
    return out


_TERRACE_ACTUAL_WAY = Way("terrace_step", "retaining_wall",
                          "apron_terrace_actual_step", "", [], [], {})
# The straddling-pair window (flip-readiness v2 §3(b)).  A pair speaks
# for the joint's own step only when both vertices sit close to the joint
# line AND close to each other: a LONG window folds lawful cap-graded
# relief into the number, which is how the emitter's flank MEANS declared
# ≤1.994 m while shipping 5.52 m faces (defect D2).
# The window is LAW (``emit.toml [terrace] straddle_perp_m`` /
# ``straddle_pair_m``): ``pipeline/band_road_wall`` declares the band's wall
# against a road with the same window (#951).
try:
    from auto_patch_v2.law import tables as _V2_STRADDLE_T
    _TERRACE_STRADDLE_PERP_M = float(
        _V2_STRADDLE_T.load_default().tables.emit.terrace.straddle_perp_m)
    _TERRACE_STRADDLE_PAIR_M = float(
        _V2_STRADDLE_T.load_default().tables.emit.terrace.straddle_pair_m)
except Exception:                                    # pragma: no cover
    _TERRACE_STRADDLE_PERP_M = 5.0
    _TERRACE_STRADDLE_PAIR_M = 5.0
_TERRACE_STEP_QUANT_M = 0.11        # 2 x emit rounding + weld noise
# The joint FACE's own width — the band the lower panel retreats by.
# Read from the emitter's constant so the two never drift.
try:
    from harness.law_support.contiguity import (
        STACKED_WALL_RETREAT_M as _WALL_RETREAT_M)
except Exception:                                    # pragma: no cover
    _WALL_RETREAT_M = 0.6


class _VertexBoxIndex:
    """The vertices that CAN lie within ``reach_m`` of a polyline — the
    candidate filter of ``_check_terrace_actual_step``'s straddle reading
    (#2008: every vertex against every segment of every joint kept a
    KMCI census busy for tens of minutes).  A vertex outside the
    polyline's bounding box grown by ``reach_m`` plus a metre of margin is
    farther than ``reach_m`` from every segment, so the exact distance
    test would reject it; the rest come back in their original order, a
    non-finite coordinate always among them."""

    #: metres beyond ``reach_m``: far above any rounding of the distance
    MARGIN_M = 1.0

    def __init__(self, verts, reach_m: float) -> None:
        import numpy as np
        self.verts = verts
        self.reach = float(reach_m) + self.MARGIN_M
        xy = np.array([(v[0], v[1]) for v in verts], dtype=float).reshape(-1, 2)
        self.x, self.y = xy[:, 0], xy[:, 1]
        self.odd = ~(np.isfinite(self.x) & np.isfinite(self.y))

    def candidates(self, pts) -> list:
        if len(pts) < 2 or not self.verts:
            return list(self.verts)
        xs = [float(q[0]) for q in pts]
        ys = [float(q[1]) for q in pts]
        if not all(map(math.isfinite, xs + ys)):
            return list(self.verts)
        r = self.reach
        keep = (((self.x >= min(xs) - r) & (self.x <= max(xs) + r)
                 & (self.y >= min(ys) - r) & (self.y <= max(ys) + r))
                | self.odd)
        return [self.verts[i] for i in keep.nonzero()[0].tolist()]


def _seg_point_distance(px: float, py: float, a, b) -> float:
    """Point-to-segment distance in the check's metre frame."""
    (ax, ay), (bx, by) = a, b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 < 1e-12:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / L2
    t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


from check_grade_lib.families.wall_outline_step import (  # noqa: E402,I001
    pair_key as _wall_pair_key,
    wall_outline_rows as _wall_outline_rows,
)


def _wall_outlines_m(terrace_joints_ll, ll_to_m) -> list:
    """The pack-wall terraces whose points close into an OUTLINE (not a
    walled tunnel mouth), as ``(points_m, declared step)`` — reading 3 of
    :func:`_check_terrace_actual_step`."""
    out = []
    for row in (terrace_joints_ll or []):
        pts = row.get("points") or []
        if row.get("kind") != WALL_TERRACE_JOINT_KIND or _is_mouth_wall_joint(row) \
                or len(pts) < 4 or list(pts[0]) != list(pts[-1]):
            continue
        out.append(([ll_to_m(float(la), float(lo)) for (la, lo) in pts],
                    _declared_joint_step(row)))
    return out


def _check_terrace_actual_step(terrace_joints_m, ways, nodes, ll_to_m,
                               max_grade: float,
                               wall_outlines_m=None) -> List[Violation]:
    """§3(b) THE HONEST INSTRUMENT: the ACTUAL emitted step per declared
    joint, recomputed from the PATCH — never read out of the sidecar.

    Two readings, both from emitted geometry:

    1. NEAREST STRADDLING VERTEX PAIRS.  For emitted pavement vertices
       ``m``, ``n`` on OPPOSITE sides of the joint line, both within
       ``_TERRACE_STRADDLE_PERP_M`` of it and within
       ``_TERRACE_STRADDLE_PAIR_M`` of each other in plan, the law allows
       ``|Δz| ≤ step_m + cap·planar(m, n) + quant``.  Each vertex is
       paired with its NEAREST opposite-side partner only — a long
       window would fold lawful cap-graded relief into the reading, which
       is the exact error the emitter's flank means made.
    2. THE EMITTED JOINT FACE.  An ``apron_terrace_joint`` retaining wall
       IS the vertical step the simulator draws, so its own altitude
       delta is the actual step at its joint, with no window at all.
    3. A PACK WALL'S WHOLE OUTLINE (``wall_outlines_m``; owner RULINGS
       2026-10-28s (2), #507): every pair whose segment touches the wall
       (``check_grade_lib.families.wall_outline_step``) — reading 1 sides
       a vertex by the outline, and both faces of a wall are outside it.

    ``panel_lo``/``panel_hi``/``actual_step_m`` in the sidecar are REPORT
    fields; this check trusts none of them.
    """
    if not terrace_joints_m and not wall_outlines_m:
        return []
    out: List[Violation] = []
    # ── reading 2: the emitted faces ────────────────────────────────
    for w in ways:
        if (w.tags.get("ref") or "") != "apron_terrace_joint":
            continue
        zs = [z for z in (w.elevs or []) if z is not None]
        if len(zs) < 2:
            continue
        pts = [ll_to_m(*nodes[n]) for n in w.nids if n in nodes]
        if not pts:
            continue
        # ── ACROSS the band, not along it (D2 lockstep) ─────────────
        # The face is minted PER STATION now, so its two long edges
        # follow the panels and ``max(zs) − min(zs)`` over the whole
        # polygon would fold LAWFUL along-joint relief into the reading
        # — the same error the emitter's whole-joint flank means made.
        # The step a face expresses is the delta between vertices that
        # face each other ACROSS the retreat band: each vertex is paired
        # with its nearest partner at a planar distance in
        # ``[0.3·retreat, 3·retreat]``, and the allowance is the law's
        # own ``step + cap·d``.
        _zl = list(w.elevs or [])
        _pairs: List[Tuple[float, float]] = []       # (|dz|, planar)
        for _i, (_pi, _zi) in enumerate(zip(pts, _zl)):
            if _zi is None:
                continue
            _best = None
            for _j, (_pj, _zj) in enumerate(zip(pts, _zl)):
                if _j == _i or _zj is None:
                    continue
                _d = math.hypot(_pj[0] - _pi[0], _pj[1] - _pi[1])
                if _d < 0.3 * _WALL_RETREAT_M or _d > 3.0 * _WALL_RETREAT_M:
                    continue
                if _best is None or _d < _best[1]:
                    _best = (abs(float(_zi) - float(_zj)), _d)
            if _best is not None:
                _pairs.append(_best)
        if not _pairs:
            continue
        delta, _pair_d = max(_pairs, key=lambda r: r[0] - r[1])
        # the joint this face belongs to = the nearest declared line
        best = None
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        for (jpts, step) in terrace_joints_m:
            d = min(_seg_point_distance(cx, cy, jpts[k], jpts[k + 1])
                    for k in range(len(jpts) - 1))
            if best is None or d < best[0]:
                best = (d, step)
        if best is None:
            continue
        allow = best[1] + max_grade * _pair_d + _TERRACE_STEP_QUANT_M
        if delta <= allow:
            continue
        out.append(Violation(
            grade_pct=100.0, excess_pct=100.0,
            distance_m=_pair_d, de_m=delta,
            way_a=w, way_b=_TERRACE_ACTUAL_WAY,
            pt_a=pts[0], pt_b=pts[-1],
            elev_a=max(zs), elev_b=min(zs)))
    # ── reading 1: nearest straddling pairs ─────────────────────────
    verts: List[Tuple[float, float, float, Way]] = []
    for w in ways:
        if _role_grade_limit(w, 1.0) is None:
            continue                       # skip-list roles (walls etc.)
        for nid, z in zip(w.nids, w.elevs or []):
            if z is None or nid not in nodes:
                continue
            x, y = ll_to_m(*nodes[nid])
            verts.append((x, y, float(z), w))
    seen: set = set()
    near_joint = _VertexBoxIndex(verts, _TERRACE_STRADDLE_PERP_M)
    for (jpts, step) in (terrace_joints_m or []):
        pos: List[Tuple[float, float, float, Way]] = []
        neg: List[Tuple[float, float, float, Way]] = []
        for (x, y, z, w) in near_joint.candidates(jpts):
            best_d = None
            best_k = 0
            for k in range(len(jpts) - 1):
                d = _seg_point_distance(x, y, jpts[k], jpts[k + 1])
                if best_d is None or d < best_d:
                    best_d, best_k = d, k
            if best_d is None or best_d > _TERRACE_STRADDLE_PERP_M:
                continue
            (ax, ay), (bx, by) = jpts[best_k], jpts[best_k + 1]
            s = (bx - ax) * (y - ay) - (by - ay) * (x - ax)
            if abs(s) < 1e-12:
                continue
            (pos if s > 0 else neg).append((x, y, z, w))
        if not pos or not neg:
            continue
        for (x1, y1, z1, w1) in pos:
            best = None
            for (x2, y2, z2, w2) in neg:
                d = math.hypot(x2 - x1, y2 - y1)
                if d > _TERRACE_STRADDLE_PAIR_M:
                    continue
                if best is None or d < best[0]:
                    best = (d, x2, y2, z2, w2)
            if best is None:
                continue
            (d, x2, y2, z2, w2) = best
            if abs(z1 - z2) <= step + max_grade * d + _TERRACE_STEP_QUANT_M:
                continue
            out.append(Violation(
                grade_pct=(abs(z1 - z2) / d * 100.0) if d > 1e-6 else 100.0,
                excess_pct=100.0, distance_m=d, de_m=abs(z1 - z2),
                way_a=w1, way_b=w2, pt_a=(x1, y1), pt_b=(x2, y2),
                elev_a=z1, elev_b=z2))
            seen.add(_wall_pair_key((x1, y1, z1, w1), (x2, y2, z2, w2)))
    # ── reading 3: a pack wall's whole outline (28s (2), #507) ──────
    out.extend(_wall_outline_rows(wall_outlines_m or [], verts,
                                  _TERRACE_STRADDLE_PAIR_M, max_grade,
                                  _TERRACE_STEP_QUANT_M, seen))
    return out


#: PAIRS THE CROWN FIELD CANNOT PRICE — one endpoint carries a declared
#: NONZERO crown drop, the other is absent from the field, and the measured
#: step falls INSIDE the interval of designed steps the field is compatible
#: with (``grade_law.crown_pair_offset_clamped``).  The pair stays in the
#: domain and is judged at its most favourable compatible target, so nothing
#: is blinded — a pair over cap under EVERY compatible declaration still
#: reports its full excess.  Counted per role by
#: ``iter_shape_grade_constraints`` and REPORTED by ``run_checks``: the count
#: is a gap in the DECLARATION, and a census that hid it would hide exactly
#: the emitter defect that makes these pairs unpriceable.  Reporter-only;
#: nothing adjudicates on it.
_CROWN_UNKNOWN_PAIRS: Dict[str, int] = defaultdict(int)


def _stretches_to_m(stretches_ll: Optional[list],
                    nodes: Dict[str, Tuple[float, float]],
                    ll_to_m) -> Optional[list]:
    """Sidecar ``stretches`` (``[[[lat, lon]…], cL, letter, ref]``) as
    ``(points_m, cap, ring_nids)``: the polyline in the audit's metre
    frame, its cap, and the node ids of its vertices (identity by the
    sidecar's 7-dp lat/lon key, ``None`` where the patch has no node)."""
    if not stretches_ll:
        return None
    key_of = {(round(la, 7), round(lo, 7)): nid for nid, (la, lo) in nodes.items()}
    out = []
    for entry in stretches_ll:
        pts_ll = entry[0]
        if len(pts_ll) < 2:
            continue
        pts_m = [ll_to_m(float(la), float(lo)) for la, lo in pts_ll]
        nids = [key_of.get((round(float(la), 7), round(float(lo), 7)))
                for la, lo in pts_ll]
        out.append((pts_m, float(entry[1]), nids))
    return out


def _junction_stretch_crossings(ways: List["Way"],
                                nodes: Dict[str, Tuple[float, float]],
                                stretches_m: Optional[list]
                                ) -> Dict[int, list]:
    """Per JUNCTION way (``grade_law.JUNCTION_ROLES``): the stretches
    CROSSING it — those with an edge on its ring (two consecutive stretch
    vertices both ring nodes), as ``(points_m, cap)`` — the v2 verify
    reader's own crossing test (``verify.within.crossing_stretches``).
    Keyed by ``id(way)``; a way with no crossing stretch is absent."""
    out: Dict[int, list] = {}
    if not stretches_m:
        return out
    for w in ways:
        if law_role(w) not in _WELD_HUB_ROLES:
            continue
        ring = set(w.nids[:-1] if (len(w.nids) > 1 and w.nids[0] == w.nids[-1])
                   else w.nids)
        crossing = [(pts, cap) for pts, cap, nids in stretches_m
                    if any(u is not None and w_ is not None and u in ring and w_ in ring
                           for u, w_ in zip(nids, nids[1:]))]
        if crossing:
            out[id(w)] = crossing
    return out


def _point_polyline_dist(px: float, py: float, pts) -> float:
    best = float("inf")
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        vx, vy = bx - ax, by - ay
        l2 = vx * vx + vy * vy
        if l2 < 1e-18:
            continue
        t = ((px - ax) * vx + (py - ay) * vy) / l2
        t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
        d = math.hypot(px - (ax + t * vx), py - (ay + t * vy))
        if d < best:
            best = d
    return best


def _junction_stretch_cap(c: "ShapePairConstraint", crossings: Dict[int, list],
                          max_grade: float, tie_m: float = 1e-6
                          ) -> Optional[float]:
    """THE NEAREST-STRETCH CAP for one junction pair (RULINGS 2026-09-04y):
    the cap of the crossing stretch nearest the pair's midpoint (the
    strictest among stretches tied within ``tie_m``), or ``None`` when the
    pair is not a body-cap pair of a crossed junction — a cross-section
    pair, or one the law priced at another cap (frontage, apron portion,
    fan ramp) keeps that cap.  The v2 generator and verify reader apply
    the identical rule (``constraints.stretches.nearest_line_cap``)."""
    crossing = crossings.get(id(c.way))
    if not crossing or c.transverse_road:
        return None
    body = _role_grade_limit(c.way, max_grade)
    if body is None or abs(c.cap - body) > 1e-12:
        return None
    mx, my = 0.5 * (c.xa + c.xb), 0.5 * (c.ya + c.yb)
    best_d, best_cap = float("inf"), body
    for pts, cap in crossing:
        d = _point_polyline_dist(mx, my, pts)
        if d < best_d - tie_m:
            best_d, best_cap = d, cap
        elif abs(d - best_d) <= tie_m:
            best_cap = min(best_cap, cap)
    return best_cap


def _stretch_node_index(stretches_m: Optional[list]) -> Dict[str, list]:
    """Node id -> ``[(stretch ordinal, cap)]`` over the sidecar stretches —
    the per-stretch pair law's membership test by IDENTITY (the v2
    generator's ``compose_pairs``: a vertex is ON a stretch when it is one
    of the stretch's own vertices)."""
    out: Dict[str, list] = {}
    for k, (_pts, cap, nids) in enumerate(stretches_m or []):
        for nid in nids:
            if nid is not None:
                out.setdefault(nid, []).append((k, cap))
    return out


#: §40 (2) as amended (owner RULINGS 2026-09-13dd): a vertex this far PAST
#: the runway's published half width is a SHOULDER vertex.  The identity
#: spacing's scale: a vertex ON the shared edge is carried by the runway
#: slab as well and keeps the runway's own cap.
_SHOULDER_EDGE_TOL_M = 0.5


def late_stage_unknown_nodes(ways: List["Way"], late_stage: Optional[dict]) -> set:
    """THE LAST STAGE'S UNKNOWNS, read off the patch (spec §55 (15) rule B
    2): the node ids every way carrying which is a GAP-PART way
    (``model.planar.is_gap_ref``) or a published FOLLOWER ribbon (sidecar
    ``late_stage.followers``), and none is anything else — the patch-level
    mirror of ``pipeline/stage_one_map.late_followers`` less ``late_fixed``:
    a node on any standing way is a CONSTANT of that stage (and the
    identity merge at emit puts a follower within the identity spacing of
    a constant ON the standing way, so it reads constant here as
    ``held_at_identity`` reads it there).  Built once per census run; a
    patch whose sidecar carries no ``late_stage`` (no last stage ran)
    yields the empty set and every family reads exactly as before."""
    if not late_stage:
        return set()
    followers = {str(r) for r in (late_stage.get("followers") or ())}
    free: set = set()
    held: set = set()
    for w in ways:
        ref = (getattr(w, "tags", None) or {}).get("ref", "")
        (free if _is_gap_ref(ref) or ref in followers else held).update(w.nids)
    return free - held


class _WeldNodes(dict):
    """``{node id: give}`` (:func:`weld_widened_nodes`) carrying ``faces`` —
    ``{node id: delta}``, the over-cap GRADE of the widened pavement face a
    node lies on (spec §57 (3) (ii-b))."""
    faces: Dict[str, float]

    def __bool__(self) -> bool:
        return bool(len(self) or self.faces)


def weld_widened_nodes(nodes, platforms: Optional[list]) -> Dict[str, float]:
    """WHERE THE PAVEMENT GAVE TO WELD TO A PAD, read off the patch (owner
    RULINGS 2026-10-08c (4) / 08d (2); spec §57 (3) (ii-b)/(ii-c)), from the
    sidecar's ``platforms[].weld_widened`` — ``{"floor_m", "delta_pct",
    "face_nodes": [[lat, lon], ...], "contacts": [[lat, lon, give_m], ...]}``,
    written by the engine for a held block whose frontage no one flat level
    reaches by less than the terrace floor (``constraints/weld_floor``).

    Two readings, each the generator's own inequality by the engine's own
    number, both joined by the canonical 11-decimal identity: a pavement
    pair whose TWO nodes are ``face_nodes`` — the vertices of the faces the
    closing contacts touch, the very set the engine widens on (the record's
    ``faces`` refs name MORE faces than that and are not read) — answers to
    ``(cap + delta)·d`` (``.faces``: ``{node id: delta}``); a pair NAMING a
    listed contact (a weld the projection sealed, or one the LP relaxed)
    answers to ``cap·d + give`` (the mapping itself).  Empty without the
    record: every family then reads exactly as before."""
    want: Dict[tuple, float] = {}
    on_face: Dict[tuple, float] = {}
    for rec in platforms or ():
        w = rec.get("weld_widened") if isinstance(rec, dict) else None
        if not w:
            continue
        floor = float(w.get("floor_m") or 0.0)
        for c in (w.get("contacts") or ()):
            k = (round(float(c[0]), 11), round(float(c[1]), 11))
            give = min(float(c[2]), floor) if len(c) > 2 else floor
            want[k] = max(want.get(k, 0.0), give)
        delta = float(w.get("delta_pct") or 0.0) / 100.0
        if delta > 0.0:
            for c in (w.get("face_nodes") or ()):
                k = (round(float(c[0]), 11), round(float(c[1]), 11))
                on_face[k] = max(on_face.get(k, 0.0), delta)
    out = _WeldNodes()
    out.faces = {}
    for nid, ll in (nodes.items() if want or on_face else ()):
        k = (round(float(ll[0]), 11), round(float(ll[1]), 11))
        g = want.get(k)
        if g:
            out[nid] = g
        dl = on_face.get(k)
        if dl:
            out.faces[nid] = dl
    return out


def _weld_give(weld_nodes: Optional[dict], na, nb, d: float = 0.0) -> float:
    """What a pair gives where the pavement welds to a misfit pad
    (:func:`weld_widened_nodes`): the larger contact give of its two nodes,
    plus ``delta·d`` when BOTH lie on a widened face (the smaller delta)."""
    if not weld_nodes:
        return 0.0
    faces = getattr(weld_nodes, "faces", None) or {}
    fa, fb = faces.get(na, 0.0), faces.get(nb, 0.0)
    return (max(weld_nodes.get(na, 0.0), weld_nodes.get(nb, 0.0))
            + (min(fa, fb) * float(d) if fa and fb else 0.0))


def late_stage_floor_m(late_stage: Optional[dict]) -> float:
    """The floor the last stage WIDENED its all-unknown ceilings by (sidecar
    ``late_stage.floor_m``; §55 (5), (15) rule B): the stage's own number,
    read back — never a copy of the law key.  0 without the record."""
    return float((late_stage or {}).get("floor_m") or 0.0)


def shoulder_nids(ways: List["Way"], nodes, ll_to_m,
                  runway_axes_ll: Optional[list]) -> set:
    """§40 (2) as amended (owner RULINGS 2026-09-13dd): the node ids of
    RUNWAY-role vertices lying BEYOND their runway's own half width — the
    SHOULDER vertices, pavement that joined the runway body under §40 (1).

    THE LINE IS THE SOLVE'S, NEVER THIS READER'S (the sidecar's
    ``runway_axes``: ``[ref, lat_a, lon_a, lat_b, lon_b, half_m]`` from
    the apt.dat ends and width).  It cannot be re-derived here from the
    runway RINGS — a shoulder is a runway ring, and fitting the width to
    the rings would read the shoulder as part of the runway and never
    find its own line (the same trap ``constraints.strips.runway_groups``
    had).  A patch with no ``runway_axes`` key yields the empty set and
    every runway vertex is priced at the runway cap, exactly as before.

    The half width is grown by the identity spacing so a vertex ON the
    shared edge — one the runway slab and the shoulder both carry — stays
    a RUNWAY vertex at the runway's own cap."""
    if not runway_axes_ll:
        return set()
    axes = []
    for r in runway_axes_ll:
        if len(r) < 6:
            continue
        ax, ay = ll_to_m(float(r[1]), float(r[2]))
        bx, by = ll_to_m(float(r[3]), float(r[4]))
        L = math.hypot(bx - ax, by - ay)
        if L <= 0.0:
            continue
        axes.append((str(r[0]), ax, ay, (bx - ax) / L, (by - ay) / L,
                     float(r[5]) + _SHOULDER_EDGE_TOL_M))
    if not axes:
        return set()
    by_ref = {a[0]: a for a in axes}
    out = set()
    for w in ways:
        if law_role(w) != "runway":
            continue
        a = by_ref.get(w.tags.get("ref", ""))
        if a is None or a[5] <= 0.0:
            continue
        _ref, ax, ay, ux, uy, half = a
        for nid in w.nids:
            ll = nodes.get(nid)
            if ll is None:
                continue
            x, y = ll_to_m(ll[0], ll[1])
            lat_off = abs(-(x - ax) * uy + (y - ay) * ux)
            if lat_off > half:
                out.add(nid)
    return out


def _shoulder_cap(c: "ShapePairConstraint", nids: set,
                  cap: Optional[float]) -> Optional[float]:
    """The cap of a within-shape pair BOTH of whose nodes are shoulder
    vertices (:func:`shoulder_nids`): the shoulder's own transverse
    maximum, published by the solve (``shoulder_transverse_max``).  A
    pair with one node on the runway proper keeps the runway's cap — the
    strictest law either endpoint stands under.  ``None`` for every other
    pair, and for a patch that published no cap."""
    if not nids or cap is None or c.transverse_road:
        return None
    if law_role(c.way) != "runway":
        return None
    if c.nid_a not in nids or c.nid_b not in nids:
        return None
    return cap if cap > c.cap else None


def _runway_published_cap(c: "ShapePairConstraint",
                          caps: Optional[Dict[str, float]]) -> Optional[float]:
    """§50.2 Y20: the cap a within-shape pair on a RUNWAY-FAMILY way is
    priced at when the patch published one (sidecar ``runway_caps``, the
    EFFECTIVE cap the build itself priced this runway at).

    This file's own table is flat 1.5 % for every runway (v1
    ``ROLE_GRADE_LIMITS``), which 18f makes wrong in BOTH directions:
    too strict for code 1/2 and for any runway whose cap yielded to its
    pins, too loose for an un-yielded code 4 at 1.25 %.  The published
    value is the law the build ran under, so it is the law this census
    judges.  ``None`` for a pair on a way with no record (an old patch
    reads exactly as before), for a cross-section pair, or where the
    published cap equals the one already in hand."""
    if not caps or c.transverse_road or law_role(c.way) not in _CROWN_RUNWAY_ROLES:
        return None
    refs = (c.way.ref or "").split("+")
    vals = [caps[r] for r in refs if r in caps]
    if not vals:
        return None
    got = max(vals)
    return None if abs(got - c.cap) <= 1e-12 else got


def _common_stretch_cap(c: "ShapePairConstraint", on: Dict[str, list],
                        max_grade: float) -> Optional[float]:
    """THE PER-STRETCH PAIR LAW on a taxi RECT (plane) shape (RULINGS
    2026-09-04t-3 / 04y: "a pair on one stretch holds that stretch's cap,
    any other pair the face's strictest crossing letter"): a body-cap
    pair whose two nodes both lie on ONE published stretch reads the
    looser common stretch's cap, never below the face's own — exactly
    ``constraints.stretches.compose_pairs`` and the v2 verify reader.
    ``None`` for every other pair (a cross-section, a frontage / portion
    pair, a shape outside the rect family, a pair on no common stretch).
    Measured at LEMD 2026-09-05: 40 rows on B (3 %) stretches crossing
    E/F (1.5 %) cross_connectors read at the face cap by this reader
    alone — the generator and v2 verify priced them at 3 %."""
    if not on or c.transverse_road or law_role(c.way) not in _SLOPING_RECT_OSM_ROLES:
        return None
    sa, sb = on.get(c.nid_a), on.get(c.nid_b)
    if not sa or not sb:
        return None
    ks = {k for k, _cap in sb}
    common = [cap for k, cap in sa if k in ks]
    if not common:
        return None
    body = _role_grade_limit(c.way, max_grade)
    if body is None or abs(c.cap - body) > 1e-12:
        return None
    return max(body, max(common))


#: THE TAXI BOX TALLY (RULINGS 2026-09-06q (1)) — per ``run_checks``:
#: how many taxi-family within-shape pairs under ``withdrawn_chord_min_m``
#: were priced as the BOX, how many lay inside it, how many over it and
#: how many found no stretch axis (priced as the chord).  Read by
#: ``harness/census.py`` beside the withdrawn-law heading; cleared at the
#: top of every run, like ``_CROWN_UNKNOWN_PAIRS``.
_TAXI_BOX_STATS: Dict[str, int] = defaultdict(int)
#: THE APRON PREFERENCE FIGURE (RULINGS 2026-09-06w (2)): on a patch whose
#: sidecar carries ``apron_tier``, every apron-law pair is judged at the
#: HARD cap (``max``) and tallied here against the PREFERRED cap —
#: ``rows``, ``over_preference`` (built grade over ``preferred`` beyond
#: the pair's quantisation envelope), ``max_grade``, and the same per
#: shapeID under ``faces``.  A report figure, never a violation.
_APRON_PREF_STATS: Dict[str, Any] = {}


def _apron_tier_pair(c: "ShapePairConstraint", strict_cap: float, hard_cap: float) -> bool:
    """Whether ``c`` is priced by the APRON LAW: a pair of an ``apron`` /
    ``building`` way, or a 04t-2 portion pair of any way
    (``_apron_portion_pair``), priced between the strict apron cap and
    the tier's hard cap — the strict cap itself, or the v1 corridor credit
    (08-24b: an apron pair inside a taxi corridor reads the corridor's
    1.5 %, ``grade_law.classify_pair``), which the hard cap now equals.  A
    pair some other law tightened BELOW the strict cap (a frontage
    minimum, a cross-section) keeps that cap and is not tallied."""
    if c.cap < strict_cap - 1e-12 or c.cap > hard_cap + 1e-12:
        return False
    return law_role(c.way) in ("apron", "building") or \
        _apron_portion_pair(c.way, c.nid_a, c.nid_b)


def _apron_tier_read(c: "ShapePairConstraint", de: float, allowance: float,
                     tier: dict) -> float:
    """Judge an apron-law pair at the tier's HARD cap (the allowance
    shifted by the cap difference, every other envelope term kept) and
    tally the pair against the PREFERRED cap; returns the allowance."""
    st = _APRON_PREF_STATS
    if not st:
        st.update({"preferred": float(tier["preferred"]), "max": float(tier["max"]),
                   "rows": 0, "over_preference": 0, "max_grade": 0.0, "faces": {}})
    hard, pref = st["max"], st["preferred"]
    if c.cap != hard:
        allowance += (hard - c.cap) * c.dist
        c.cap = hard
    q = _pair_quant_noise_m(c.way)
    grade = max(0.0, de - q) / c.dist if c.dist > 0.0 else 0.0
    sid = str(c.way.tags.get("shapeID") or c.way.wid)
    f = st["faces"].setdefault(sid, {"rows": 0, "over_preference": 0, "max_grade": 0.0})
    f["rows"] += 1
    st["rows"] += 1
    if de > (pref + GRADE_MATERIALITY) * c.dist + q:
        f["over_preference"] += 1
        st["over_preference"] += 1
    f["max_grade"] = max(f["max_grade"], round(grade, 6))
    st["max_grade"] = max(st["max_grade"], round(grade, 6))
    return allowance
#: The family key the box rows are filed under (RULINGS 2026-09-06s):
#: their own, beside ``within_shape`` — the harness census reads them
#: apart and the v2 verify's ``taxi_box`` family is its twin.
TAXI_BOX_FAMILY = "taxi_box"


class _StretchBox:
    """THE SHORT-CHORD BOX (RULINGS 2026-09-06q (1)): a taxi-family
    within-shape pair SHORTER than ``emit.within_shape.withdrawn_chord_
    min_m`` is priced against the nearest published stretch AXIS
    (sidecar ``stretches``: ``[[[lat, lon]…], cL, letter, ref]``) as the
    box ``|Δz| ≤ cL·|Δs| + cT·|Δt|`` — ``Δs`` along the axis, ``Δt``
    across it, ``cL`` the stretch's own longitudinal cap, ``cT`` the
    letter's transverse cap (``ruleset.taxi.transverse``) — never the
    isotropic chord ``cap × distance``: a lawful 1.5 % diagonal across a
    1.5 % transverse fall reads up to 2.1 % on the chord, and the chord
    reading minted 3,722 rows on HECA's lawful diagonals (06q).  A chord
    of ``withdrawn_chord_min_m`` or longer is the census's
    ``withdrawn_law_05aa`` stamp, not this reading.  THE AXIS IS THE
    NEAREST OF THE MAP (RULINGS 2026-09-06s, generator law: "against the
    nearest stretch axis"): the grid neighbourhood first, the whole index
    when it holds no segment — ``no_axis`` (the chord) only on a patch
    whose stretches are all degenerate.
    KEYED ON THE v2 SIDECAR: only a patch publishing ``stretches`` (the v2
    emitter's key; v1 publishes none) builds one — a v1 patch reads
    exactly as before."""

    def __init__(self, stretches_ll: list, ll_to_m, law) -> None:
        self.min_m = float(law.tables.emit.within_shape.withdrawn_chord_min_m)
        self.taxi_roles = frozenset(law.tables.precedence.taxi_family.members)
        self.cell = self.min_m
        self.segs: list = []          # (ax, ay, ux, uy, length, cL, cT)
        self.grid: Dict[Tuple[int, int], list] = {}
        for entry in stretches_ll or []:
            pts_ll, cap = entry[0], float(entry[1])
            letter = entry[2] if len(entry) > 2 else None
            ct = law.ruleset.taxi.transverse.value(None, letter)
            if ct is None or len(pts_ll) < 2:
                continue
            pts = [ll_to_m(float(la), float(lo)) for la, lo in pts_ll]
            for (ax, ay), (bx, by) in zip(pts, pts[1:]):
                L = math.hypot(bx - ax, by - ay)
                if L < 1e-9:
                    continue
                k = len(self.segs)
                self.segs.append((ax, ay, (bx - ax) / L, (by - ay) / L, L, cap, float(ct)))
                for gx in range(int(min(ax, bx) // self.cell), int(max(ax, bx) // self.cell) + 1):
                    for gy in range(int(min(ay, by) // self.cell), int(max(ay, by) // self.cell) + 1):
                        self.grid.setdefault((gx, gy), []).append(k)

    def applies(self, c: "ShapePairConstraint") -> bool:
        """A taxi-family body pair under the floor (never a road
        cross-section, which is its own family)."""
        return (bool(self.segs) and not c.transverse_road and c.dist < self.min_m
                and law_role(c.way) in self.taxi_roles)

    def nearest(self, x: float, y: float):
        """``(ux, uy, cL, cT)`` of the nearest stretch segment within two
        grid cells (2 × ``withdrawn_chord_min_m``) of ``(x, y)``, or
        ``None``."""
        cx, cy = int(x // self.cell), int(y // self.cell)
        ks: list = []
        for dx in (-2, -1, 0, 1, 2):
            for dy in (-2, -1, 0, 1, 2):
                ks.extend(self.grid.get((cx + dx, cy + dy), ()))
        best = self._best(x, y, ks) if ks else None
        # the guaranteed radius (``stretches.AxisIndex.nearest``): a segment
        # outside the 5x5 block is nearer only past the point's distance
        # to the block's edge — then the whole map decides (06s)
        reach = min(x - (cx - 2) * self.cell, (cx + 3) * self.cell - x,
                    y - (cy - 2) * self.cell, (cy + 3) * self.cell - y)
        if best is None or best[0] > reach:
            best = self._best(x, y, range(len(self.segs)))
        return None if best is None else best[1:]

    def tied(self, x: float, y: float, tie_m: float = 1e-6):
        """Every segment at the nearest distance (within ``tie_m``) as
        ``(ux, uy, cL, cT)`` — a corner of one polyline, or two stretches'
        intersection (``stretches.AxisIndex._tied``)."""
        near = self.nearest(x, y)
        if near is None:
            return []
        # The segments of the 5 x 5 cell block first (#2008: the whole map
        # per short taxi pair): every other segment lies farther than
        # ``reach``, so when the block's nearest is clear of ``reach`` by
        # more than ``tie_m`` (and a millimetre of margin) no outside
        # segment can be the nearest or tie with it.  Else the whole map.
        cx, cy = int(x // self.cell), int(y // self.cell)
        ks = sorted({k for dx in (-2, -1, 0, 1, 2) for dy in (-2, -1, 0, 1, 2)
                     for k in self.grid.get((cx + dx, cy + dy), ())})
        reach = min(x - (cx - 2) * self.cell, (cx + 3) * self.cell - x,
                    y - (cy - 2) * self.cell, (cy + 3) * self.cell - y)
        ds = self._distances(x, y, ks)
        if not ds or min(d for d, *_r in ds) + tie_m + 1e-3 >= reach:
            ds = self._distances(x, y, range(len(self.segs)))
        d0 = min(d for d, *_r in ds)
        return [(ux, uy, cl, ct) for d, ux, uy, cl, ct in ds if abs(d - d0) <= tie_m]

    def _distances(self, x: float, y: float, ks) -> list:
        """``(distance, ux, uy, cL, cT)`` of the segments ``ks``, in order."""
        ds = []
        for k in ks:
            ax, ay, ux, uy, L, cl, ct = self.segs[k]
            t = max(0.0, min(L, (x - ax) * ux + (y - ay) * uy))
            ds.append((math.hypot(x - (ax + t * ux), y - (ay + t * uy)), ux, uy, cl, ct))
        return ds

    def _best(self, x: float, y: float, ks):
        best = None
        for k in ks:
            ax, ay, ux, uy, L, cl, ct = self.segs[k]
            t = max(0.0, min(L, (x - ax) * ux + (y - ay) * uy))
            d = math.hypot(x - (ax + t * ux), y - (ay + t * uy))
            if best is None or d < best[0]:
                best = (d, ux, uy, cl, ct)
        return best

    def budget(self, c: "ShapePairConstraint"):
        """``(box_m, effective_cap)`` for the pair — the box's Δz budget
        and the isotropic cap it amounts to over the chord — or ``None``
        with no axis in reach."""
        x, y = 0.5 * (c.xa + c.xb), 0.5 * (c.ya + c.yb)
        near = self.nearest(x, y)
        if near is None:
            return None
        dx, dy = c.xb - c.xa, c.yb - c.ya
        box, cl = None, None
        # a TIE takes the strictest bound among the tied axes
        # (``stretches.AxisIndex.box_bound``: one rule, both readers)
        for ux, uy, cl_k, ct in [near, *self.tied(x, y)]:
            b = cl_k * abs(dx * ux + dy * uy) + ct * abs(dx * uy - dy * ux)
            if box is None or b < box:
                box, cl = b, cl_k
        return box, (box / c.dist if c.dist > 0.0 else cl)


def _check_within_shape(ways: List[Way],
                        nodes: Dict[str, Tuple[float, float]],
                        ll_to_m,
                        max_grade: float,
                        seam_nids: Optional[set] = None,
                        taxi_axes: Optional[list] = None,
                        routes_ll: Optional[list] = None,
                        mesh_edges_m: Optional[list] = None,
                        crown_by_nid: Optional[Dict[str, float]] = None,
                        crown_centerline_nids: Optional[set] = None,
                        pair_caps_ll: Optional[list] = None,
                        terrace_joints_m: Optional[list] = None,
                        fan_ramp_zones_m: Optional[list] = None,
                        interior_zones_m: Optional[list] = None,
                        transverse_road_out: Optional[List] = None,
                        stretches_m: Optional[list] = None,
                        face_holes_m: Optional[dict] = None,
                        taxi_box: Optional["_StretchBox"] = None,
                        taxi_box_out: Optional[List] = None,
                        apron_tier: Optional[dict] = None,
                        pad_relief_by_nid: Optional[Dict[str, float]] = None,
                        road_frame_by_nid: Optional[Dict[str, tuple]] = None,
                        neck_by_nids: Optional[Dict[tuple, float]] = None,
                        shoulder_nid_set: Optional[set] = None,
                        shoulder_cap: Optional[float] = None,
                        runway_caps_by_ref: Optional[Dict[str, float]] = None,
                        late_unknown: Optional[set] = None,
                        late_floor_m: float = 0.0,
                        weld_nodes: Optional[dict] = None,
                        ) -> List[Violation]:
    """Grade check between vertex pairs on the same way.  Consumes
    ``iter_shape_grade_constraints`` (the single source of constrained pairs)
    and flags any pair whose stored Δelev exceeds its allowance — a violation
    requires ``|de − crown_offset| > max(baked, cap*dist) + quant_noise`` (see
    ``_pair_grade_allowance`` — the flat-cap floor mirrors the plane-gradient
    law's ``cap*dist + noise``, and ``quant_noise`` is the shape's emit/weld
    envelope; crown offset is 0 for uncrowned pairs) so emit rounding and
    weld-insert micro-steps don't produce spurious sub-metre flags.

    ``transverse_road_out``: when a list is passed, ROAD CROSS-SECTION
    rows (owner ruling RULINGS 2026-08-25g) are appended THERE instead of
    to the return value — they are their own law family
    (``road_cross_section``), priced at the road's transverse limit
    rather than its longitudinal chord cap.  A row lands in exactly one
    of the two lists, never both: the ruling says the cross-section
    prices at the cross-section limit, *not* at the chord cap, so
    counting it under both caps would be pricing one pair twice.  With no
    list passed (a caller that predates the family) every row returns as
    before.

    ``taxi_box`` (RULINGS 2026-09-06q (1)): the SHORT-CHORD BOX reader,
    :class:`_StretchBox` — a taxi-family pair under ``withdrawn_chord_
    min_m`` is priced as ``cL·|Δs| + cT·|Δt|`` against the nearest
    stretch axis instead of ``cap × distance``; built only from a v2
    sidecar's ``stretches``, so a v1 patch reads exactly as before.  The
    reading is tallied in ``_TAXI_BOX_STATS`` and a surviving row carries
    ``reading = "taxi_box"``; with ``taxi_box_out`` passed the box rows
    land THERE — their own family, :data:`TAXI_BOX_FAMILY` (RULINGS
    2026-09-06s) — never in the return value.
    """
    out: List[Violation] = []
    _LIFTED_CAP_STATS["ways"] = sum(
        1 for w in ways if _lifted_cap_tag(w) is not None)     # §34 (9)
    _TAXI_YIELD_STATS["ways"] = sum(                           # 30ah (1)
        1 for w in ways if _taxi_yield_tag(w) is not None)
    _RUNWAY_CAP_STATS["ways"] = sum(                           # §50.2 Y20
        1 for w in ways if law_role(w) in _CROWN_RUNWAY_ROLES
        and any(r in (runway_caps_by_ref or {})
                for r in (w.ref or "").split("+")))
    _jsc = _junction_stretch_crossings(ways, nodes, stretches_m)
    _son = _stretch_node_index(stretches_m)
    pad_pairs: list = []                        # §56 (11) R-C
    for c in iter_shape_grade_constraints(
            ways, nodes, ll_to_m, max_grade, seam_nids, taxi_axes, routes_ll,
            mesh_edges_m=mesh_edges_m, crown_by_nid=crown_by_nid,
            crown_centerline_nids=crown_centerline_nids,
            pair_caps_ll=pair_caps_ll,
            interior_zones_m=interior_zones_m, face_holes_m=face_holes_m,
            pad_relief_by_nid=pad_relief_by_nid,
            road_frame_by_nid=road_frame_by_nid):
        de = abs((c.ea - c.eb) - c.offset)
        allowance = c.allowance
        # THE ROAD LEAVING A LOT (owner RULINGS 2026-11-25e (2), #2283): a
        # lot pair the road law prices is judged at the bound the build's
        # release gave it (sidecar ``lot_neck_pairs``), its shape's
        # quantisation envelope kept
        _nk = (neck_by_nids.get((min(c.nid_a, c.nid_b), max(c.nid_a, c.nid_b)))
               if neck_by_nids and not c.transverse_road else None)
        if _nk is not None and c.dist > 0:
            allowance = _nk + _pair_quant_noise_m(c.way)
            c.cap = _nk / c.dist
        # JUNCTION STRETCH CAPS (RULINGS 2026-09-04y, applying 04t-3): a
        # junction body pair priced at the BODY cap (never a frontage /
        # portion / cross-section pair, which the law already tightened)
        # takes the cap of the crossing stretch nearest its midpoint —
        # the letter the pavement there belongs to, not the face's
        # strictest letter.  Shifts the allowance by the cap difference so
        # every other envelope term (quantisation, terrace, fan-ramp)
        # stays exactly as the law priced it.
        # §40 (2) as amended (owner RULINGS 2026-09-13dd): a pair BOTH of
        # whose nodes are SHOULDER vertices — beyond the runway's own
        # published half width — is priced at the SHOULDER's transverse
        # maximum, not the runway's 1.5 %.  The shoulder keeps the
        # runway's DATUM, not its cross-fall; the generator and the v2
        # verify price through the same line (``runway_axes``).
        _sh = _shoulder_cap(c, shoulder_nid_set, shoulder_cap)
        if _sh is not None:
            allowance += (_sh - c.cap) * c.dist
            c.cap = _sh
        # §50.2 Y20 (owner RULINGS 2026-09-18d (3) / 18f (3)): a pair on a
        # runway-family way whose ref has a published ``runway_caps``
        # record is priced at THAT cap — above this file's flat 1.5 %
        # (code 1/2, a yielded runway) or below it (un-yielded code 4 at
        # 1.25 %).  ``_role_grade_limit`` is NOT touched, so the ramp's
        # role cap still governs ``cross_shape``, ``taxi_box`` and the
        # step families (the §34 (9) census's own reason).
        _rc = _runway_published_cap(c, runway_caps_by_ref)
        if _rc is not None:
            _RUNWAY_CAP_STATS["pairs"] += 1
            _RUNWAY_CAP_STATS["looser" if _rc > c.cap else "stricter"] += 1
            allowance += (_rc - c.cap) * c.dist
            c.cap = _rc
        _sc = _junction_stretch_cap(c, _jsc, max_grade)
        if _sc is None:
            # RECT STRETCH CAPS (RULINGS 2026-09-04y on a plane shape): a
            # pair of two nodes on ONE stretch reads that stretch's cap.
            _sc = _common_stretch_cap(c, _son, max_grade)
        if _sc is not None and _sc != c.cap:
            allowance += (_sc - c.cap) * c.dist
            c.cap = _sc
        # 30ah (1) (owner RULINGS 2026-09-30ah (1)): a body pair on a taxi
        # way TIED to a yielded runway is priced at the yielded cap the
        # build stamped — through the engine's one reader.
        _ty = _taxi_yield_pair_cap(c, _role_grade_limit(c.way, max_grade))
        if _ty is not None:
            _TAXI_YIELD_STATS["pairs"] += 1
            allowance += (_ty - c.cap) * c.dist
            c.cap = _ty
        _box = False
        if taxi_box is not None and taxi_box.applies(c):
            # THE SHORT-CHORD BOX (RULINGS 2026-09-06q (1)): the chord's
            # ``cap × distance`` is REPLACED by the box against the nearest
            # stretch axis, the quantisation envelope kept as it was.
            _bb = taxi_box.budget(c)
            if _bb is None:
                _TAXI_BOX_STATS["no_axis"] += 1
            else:
                _TAXI_BOX_STATS["pairs"] += 1
                allowance = _bb[0] + _pair_quant_noise_m(c.way)
                c.cap = _bb[1]
                _box = True
        # THE ENVELOPE TERMS AFTER THE SHAPE'S OWN BUDGET, in the law's
        # order: Σ declared terrace steps, the last stage's floor, the weld
        # give, the fan-ramp zone cap, the apron tier shift.  Each term is
        # read here ONCE (the tier read tallies); ``_pair_envelope`` adds
        # them up.  APRON TERRACE LAW (spec §5a): a within-pair edge
        # crossing a DECLARED joint is judged by the step law, not by the
        # grade cap alone — ``cap·d + Σ step``, the identical rule
        # ``apron_terrace._rewrite_edges`` bound the solver to.  One law,
        # both readers.  A pair crossing no joint is untouched, so an old
        # patch (or the gate off) reads exactly as before.
        _late = (late_floor_m if (late_unknown and not c.transverse_road
                                  and c.nid_a in late_unknown
                                  and c.nid_b in late_unknown) else None)
        # THE LAST STAGE'S FLOOR (spec §55 (5), (15) rule B): a ceiling
        # between two last-stage unknowns was WIDENED by the generator to
        # ``cap·d + floor`` (``stage_one_map.late_constraints``) — the same
        # inequality read back, by the stage's own number.
        _wg = (None if c.transverse_road
               else _weld_give(weld_nodes, c.nid_a, c.nid_b, c.dist))
        # FAN-RAMP LAW: a within-apron pair lying wholly inside a declared
        # zone is judged at the ZONE's cap — the identical rule
        # ``apron_terrace._rewrite_fan_edges`` bound the solver to.
        # RELAXING ONLY: ``max`` never tightens an allowance some other law
        # already widened.
        _zc = (_fan_ramp_pair_cap(fan_ramp_zones_m, c.xa, c.ya, c.xb, c.yb)
               if fan_ramp_zones_m else None)
        _tier = None
        if apron_tier and not _box and apron_tier.get("max") is not None \
                and apron_tier.get("preferred") is not None \
                and _apron_tier_pair(c, _APRON_MAX_GRADE, float(apron_tier["max"])):
            # THE TIERED APRON LAW (owner RULINGS 2026-09-06w): the pair is
            # judged at the HARD cap the sidecar declares and tallied
            # against the PREFERRED cap (``_APRON_PREF_STATS``); read with
            # a zero allowance it returns the cap shift alone.
            _tier = _apron_tier_read(c, de, 0.0, apron_tier)
        _terms = (_late, _wg, _zc, c.dist, _tier)
        if terrace_joints_m:
            # The step sum is the costly term (a chord against every
            # declared joint segment).  When every declared step is >= 0
            # the envelope only grows with it, so a pair already inside
            # the envelope WITHOUT it is inside WITH it and the sum is
            # never needed (#2008) — the same verdict, never computed.
            _steps_nonneg = _terrace_steps_nonneg(terrace_joints_m)
            if _steps_nonneg and de <= _pair_envelope(allowance, 0.0, *_terms):
                if _box:
                    _TAXI_BOX_STATS["inside"] += 1
                continue
            allowance = _pair_envelope(
                allowance, _terrace_step_allowance(
                    terrace_joints_m, c.xa, c.ya, c.xb, c.yb), *_terms)
        else:
            allowance = _pair_envelope(allowance, None, *_terms)
        if de <= allowance:
            if _box:
                _TAXI_BOX_STATS["inside"] += 1
            continue
        # §34 (9) THE PINCHED RAMP (owner RULINGS 2026-09-14ak/14am): the
        # within-shape LONGITUDINAL cap of a pinched ramp face is LIFTED.
        # Applied HERE — after the allowance, before the row — so it takes
        # exactly the rows it is meant to and nothing else: the pair's
        # ROAD CROSS-SECTION reading (``transverse_road_out``, a transverse
        # law the ruling does not touch) is left to its own family, and
        # ``_role_grade_limit`` is untouched, so the ramp keeps its role
        # cap in ``cross_shape``, ``taxi_box``, the step families and every
        # other reader (the 30l consumer census).
        if _lifted_cap_tag(c.way) is not None and not c.transverse_road:
            _LIFTED_CAP_STATS["pairs"] += 1
            continue
        if _box:
            _TAXI_BOX_STATS["over"] += 1
        grade = de / c.dist
        v = Violation(
            grade_pct=grade * 100,
            excess_pct=(grade - c.cap) * 100,
            distance_m=c.dist,
            de_m=de,
            way_a=c.way, way_b=c.way,
            pt_a=(c.xa, c.ya), pt_b=(c.xb, c.yb),
            elev_a=c.ea, elev_b=c.eb,
            # WHICH CAP PRICED IT (spec A1 §2a) — ``c.cap`` is the cap
            # ``grade_law.classify_pair`` returned for this very pair, so the
            # strict/5 % split is reported from the law itself, never
            # re-derived from the geometry by the reader.
            cap_pct=c.cap * 100)
        # THE ROW POINTS AT THE PAIR, NOT THE SHAPE (R19-5).  Every other
        # family's ``lat``/``lon`` is the offending way's ring centroid
        # (``run_checks._way_latlon``), which on a 1.2 km apron ring puts
        # a 148 % edge hundreds of metres from where it is — the HECA
        # attribution had to re-derive sites by hand because of it.  A
        # within-shape row has TWO known vertices, so it reports their
        # MIDPOINT; ``site_m`` (the metre-frame endpoints) is untouched.
        _lla = nodes.get(c.nid_a)
        _llb = nodes.get(c.nid_b)
        if _lla is not None and _llb is not None:
            v.lat = (_lla[0] + _llb[0]) / 2.0
            v.lon = (_lla[1] + _llb[1]) / 2.0
            v.ll_a, v.ll_b = _lla, _llb
        if _box:
            v.reading = "taxi_box"
        if transverse_road_out is not None and c.transverse_road:
            transverse_road_out.append(v)
        elif _box and taxi_box_out is not None:
            taxi_box_out.append(v)
        elif law_role(c.way) == _PAD_VERTEX_ROLE:
            pad_pairs.append((v, c.nid_a, c.nid_b))
        else:
            out.append(v)
    return out + _one_row_per_pad_vertex(pad_pairs, nodes)


#: spec §56 (11) R-C: the role whose ``within_shape`` rows are read one per
#: VERTEX — the rigid pad, ONE level plane (11j / 09c).
_PAD_VERTEX_ROLE = "building"


def _one_row_per_pad_vertex(pairs: list, nodes: Dict[str, Tuple[float, float]]
                            ) -> List[Violation]:
    """Spec §56 (11) R-C: a pad's ``within_shape`` rows, ONE PER VERTEX.

    A pad is one level plane, so a vertex standing off it (off its own
    relief target, 11j) is over the cap against EVERY ring partner and
    the pair reading counts it once per partner — the row count scales
    with the ring, not with the defect (OTHH: 813 of 1,104 rows on one
    1,111-vertex way, for six vertices).  ``pairs`` is the over-allowance
    pairs ``(row, nid_a, nid_b)`` as the pair law priced them; per way the
    vertex in the most pairs takes ONE row — its worst pair, placed AT the
    vertex — and its pairs are settled, until none is left.  The pair law
    and its allowances are untouched: a pad with no pair over has no row,
    exactly as before."""
    by_way: Dict[str, list] = {}
    for item in pairs:
        by_way.setdefault(str(item[0].way_a.wid), []).append(item)
    out: List[Violation] = []
    for _wid, left in sorted(by_way.items()):
        while left:
            worst: Dict[str, Violation] = {}
            count: Dict[str, int] = {}
            for v, na, nb in left:
                for n in (na, nb):
                    count[n] = count.get(n, 0) + 1
                    if n not in worst or v.de_m > worst[n].de_m:
                        worst[n] = v
            nid = max(count, key=lambda n: (count[n], worst[n].de_m, str(n)))
            row = dataclasses.replace(worst[nid])
            if nodes.get(nid) is not None:
                row.lat, row.lon = nodes[nid][0], nodes[nid][1]
            out.append(row)
            left = [t for t in left if nid not in (t[1], t[2])]
    return out


# Roles excluded from the route-band check: anchors themselves (runway /
# runway-interpolated crossings) and groundside surfaces (wall-separated from
# the airside network by design — they have no taxi route to a runway).
_ROUTE_BAND_SKIP_ROLES = {"runway", "runway_crossing"}


SHARED_NID_TOLERANCE_M = 0.15  # rounding-precision step at a
                                # shared OSM node (1-decimal elev)


def _check_cross_shape_proximity(
    vertices: List[Vertex],
    ways: List[Way],
    proximity_m: float,
    max_grade: float,
    terrace_joints_m: Optional[list] = None,
    basin_declared: Optional[list] = None,
    late_unknown: Optional[set] = None,
    late_floor_m: float = 0.0,
    weld_nodes: Optional[dict] = None,
    exempt: Optional[dict] = None,
) -> List[Violation]:
    """For every pair of vertices on DIFFERENT ways within
    ``proximity_m`` of each other, verify ``|de| / dist <= grade``.

    A row between two LEVELS OF ONE UNIT (:func:`same_unit_levels`: one
    root pad ref once ``/p<k>`` and ``#strip`` are stripped) is no row: it
    is counted in ``exempt`` as ``base_plane_step`` (owner RULINGS
    2026-12-04j, 12-04f (4): the step between one building's own levels is
    a near-vertical step inside the object, never graded).
    For sub-metre distances this is essentially "shared corners
    must agree on elevation".

    A pair across a DECLARED step (spec §55 (15) rule B 3) is priced on
    the excess over ``_declared_step_allowance``, as ``mid_edge_step`` /
    ``vertex_to_edge_step`` price it — this was the one grade family that
    read no joint (a knife between two gap parts is the first groundside |
    groundside pair to stand in its proximity across one).  A pair of two
    last-stage unknowns takes the stage's floor (``late_floor_m``).

    When two ways reference the SAME OSM node id, the vertices are
    geometrically identical — any non-zero elevation difference is
    a desync (we tolerate up to SHARED_NID_TOLERANCE_M for one-
    decimal rounding noise, then flag).
    """
    out: List[Violation] = []
    cell = max(proximity_m, 0.5)
    grid = _bucket_vertices(vertices, cell)
    for v_idx, v in enumerate(vertices):
        if v.elev is None:
            continue
        cx = int(math.floor(v.x / cell))
        cy = int(math.floor(v.y / cell))
        for dcx in (-1, 0, 1):
            for dcy in (-1, 0, 1):
                bucket = grid.get((cx + dcx, cy + dcy))
                if not bucket:
                    continue
                for u_idx in bucket:
                    if u_idx <= v_idx:
                        continue
                    u = vertices[u_idx]
                    if u.way_idx == v.way_idx:
                        continue
                    if u.elev is None:
                        continue
                    d = math.hypot(v.x - u.x, v.y - u.y)
                    if d > proximity_m:
                        continue
                    way_v = ways[v.way_idx]
                    way_u = ways[u.way_idx]
                    # Airside <-> groundside is separated by a clearance gap +
                    # retaining/vertical wall (user 2026-05-28): the two are NOT
                    # meant to be flush and may differ by several metres.  The
                    # STEP checks already skip this boundary; the cross-shape
                    # proximity check (same continuity assumption) must too.
                    if _airside_groundside_pair(way_v, way_u):
                        continue
                    grade_cap = _pair_grade_limit(
                        way_v, way_u, max_grade)
                    if grade_cap is None:
                        continue
                    de = abs(v.elev - u.elev)
                    # Same OSM node referenced by two ways: the
                    # only valid step is rounding noise.  Don't
                    # apply the grade rule (denominator is zero).
                    if v.nid == u.nid or d < 0.05:
                        if de <= SHARED_NID_TOLERANCE_M:
                            continue
                        out.append(Violation(
                            grade_pct=float("inf"),
                            excess_pct=float("inf"),
                            distance_m=d,
                            de_m=de,
                            way_a=way_v,
                            way_b=way_u,
                            pt_a=(v.x, v.y), pt_b=(u.x, u.y),
                            elev_a=v.elev, elev_b=u.elev))
                        continue
                    allowance = grade_cap * d + ELEV_ROUNDING_NOISE_M
                    if de <= allowance:
                        continue
                    if late_unknown and v.nid in late_unknown \
                            and u.nid in late_unknown:
                        allowance += late_floor_m
                    allowance += _weld_give(weld_nodes, v.nid, u.nid, d)
                    if terrace_joints_m or basin_declared:
                        allowance += _declared_step_allowance(
                            terrace_joints_m, basin_declared, v.x, v.y,
                            u.x, u.y, way_v, way_u, v.elev, u.elev)
                    if de <= allowance:
                        continue
                    if same_unit_levels(way_v, way_u):
                        if exempt is not None:
                            exempt["base_plane_step"] = exempt.get("base_plane_step", 0) + 1
                        continue
                    grade = de / d
                    out.append(Violation(
                        grade_pct=grade * 100,
                        excess_pct=(grade - grade_cap) * 100,
                        distance_m=d,
                        de_m=de,
                        way_a=way_v,
                        way_b=way_u,
                        pt_a=(v.x, v.y), pt_b=(u.x, u.y),
                        elev_a=v.elev, elev_b=u.elev))
    return out


def _unit_root_ref(ref) -> str:
    """A pad way ref's ROOT: ``#`` and every ``/p<k>`` stripped
    (``building5/p2#strip`` -> ``building5``; a block ``/b<k>`` stays)."""
    return re.sub(r"/p\d+(?=/|$)", "", str(ref).split("#", 1)[0])


def same_unit_levels(way_a, way_b) -> bool:
    """Two pad ways that are two LEVELS OF ONE UNIT (RULINGS 2026-12-04j):
    both ``building``, different refs, one root (:func:`_unit_root_ref`).
    Different units and a pad|pavement pair are not."""
    ta = getattr(way_a, "tags", None) or {}
    tb = getattr(way_b, "tags", None) or {}
    if ta.get("role") != "building" or tb.get("role") != "building":
        return False
    ra, rb = ta.get("ref"), tb.get("ref")
    if not ra or not rb or str(ra) == str(rb):
        return False
    return _unit_root_ref(ra) == _unit_root_ref(rb)


def _check_frontage_near_miss(ways: List[Way], nodes, ll_to_m,
                              apron_tier: Optional[dict] = None,
                              face_holes_m: Optional[dict] = None,
                              feature_ways: "Optional[List[Way]]" = None,
                              terrace_joints_m: Optional[list] = None
                              ) -> List[Violation]:
    """NEAR-MISS BUILDING FRONTAGE — the validator twin of the solve's
    near-miss frontage LAW EDGES (cycle-5 instrument-fix spec item 6).

    THE LAW (``route_profile.anchors.near_miss_building_frontage_edges``,
    STANDING).  A DSF building-pad outline and the apt.dat apron edge it
    fronts can be offset by a sub-metre source mismatch (SPJC building29 vs
    its SW apron: 0.68 m), leaving a thin unpaved sliver that defeats every
    exact-identity reconciler.  The frontage law binds ACROSS that sliver:
    for a soft-pavement (apron / junction / service_junction) ring EDGE that
    passes within ``BUILDING_FRONTAGE_NEAR_MISS_M`` of a pad, with BOTH
    endpoints canonically unshared with the pad, each endpoint must satisfy
    ``|z(endpoint) − z(pad node)| ≤ near_miss_frontage_budget(d)`` — the
    apron cap over ``d``, the endpoint's own distance to the pad polygon —
    against the pad's NEAREST ring node.

    WHY THE FAMILY EXISTS.  The law BINDS in the solve (measured edge counts:
    HEAZ 4 · SPJC 12-38 · KCLT 78-86 · HECA 118-138) but nothing measured it
    on the emitted patch.  ``cross_shape`` cannot: it is scoped to
    ``proximity_m`` = ``SHARED_VERTEX_TOL_M`` (0.5 m) and reads 0 rows
    everywhere, and a near-miss pair beyond that radius could only ever show
    up as unattributed ``within_shape`` noise, if at all.  A law with no
    census row is a law nobody can prove is enforced.

    LOCKSTEP, NOT A SECOND COPY.  The radius, the role set and the budget all
    come from ``auto_patch.config`` — the same three objects the solve's edge
    builder prices with (``BUILDING_FRONTAGE_NEAR_MISS_M``,
    ``NEAR_MISS_FRONTAGE_SOFT_ROLES``, ``near_miss_frontage_budget``).

    THE TWO SCOPE DIFFERENCES, both named rather than hidden:

    * The solve skips an endpoint that already carries a building SEAT
      (``i in building_seats``).  On the emitted patch that set is the union
      of every pad's ring nodes — seats are assigned per pad ring node — so
      that union is what is skipped here.  Conservative: a node identity has
      already reconciled is never re-judged across a sliver.
    * The solve only builds an edge for a pad that carries a CHOSEN seat
      (``build_building_seats``' airside-touch test); this reads every
      emitted ``building`` way.  A row on a pad the solve never seated is
      therefore a report that the law did not REACH that frontage, which is
      a finding about the law's scope and not a miscount — the row's own
      distance, |de| and role pair say which case it is.

    ``d`` is legitimately larger than the recognition radius on a long edge
    that grazes a pad near its middle: the law is per-ENDPOINT and the budget
    scales with each endpoint's own ``d`` (see the emitter's docstring — SPJC's
    49 m frontage edge with endpoints 1.5 m and 10 m from the pad is the type
    specimen).

    THE PAD'S HOLES (spec-author ruling 2026-09-28, lane islands, #77/#73).
    A pad is its outer ring MINUS its holes (sidecar ``face_holes`` by
    ``shapeID``, the frame ``zone_on_pavement`` already reads).  Read as
    ``Polygon(outer ring)`` alone, an apron ISLAND inside a hole (KCLT
    building84: 42 holes, 24 pieces of pav14) read as "inside the pad" at
    ``d = 0`` and was judged against the nearest OUTER-ring node — 256 of
    KCLT's 280 rows, every one of them an island vertex that IS a hole-ring
    vertex.  Now: the hole rings join the pad's canonical vertex set (a
    vertex ON a hole ring is identity-reconciled, like one on the outer
    ring), ``d`` is the distance to the pad WITH its holes, and a vertex
    inside a hole is judged against THAT hole ring's nodes (their ``z`` is
    the emitted vertex at the ring coordinate, within the 0.5 m canonical
    radius; a ring vertex with no emitted node is not a witness).

    ACROSS A DECLARED JOINT (issue #883).  The solve withholds the weld
    where the pad and the soft face lie in two SHAPES (``constraints.pads.
    frontage_contacts``: a pad never fronts across a shape joint, RULINGS
    2026-09-06n / 08k); the gap joint there is declared in
    ``terrace_joints``, and its step is forgiven exactly as the step
    families forgive it (:func:`_terrace_step_allowance`).
    """
    if (_near_miss_frontage_budget is None
            or not _NEAR_MISS_FRONTAGE_SOFT_ROLES):
        return []                       # law unavailable → report nothing
    try:
        from shapely.geometry import LineString, Point, Polygon
        from shapely.strtree import STRtree
    except ImportError:                                    # pragma: no cover
        return []
    near_m = float(_BUILDING_FRONTAGE_NEAR_MISS_M)
    cap = float(_near_miss_frontage_budget(1.0))           # the apron cap
    # THE TIERED APRON LAW (owner RULINGS 2026-09-06w): a frontage row is an
    # apron-law row (a stand entry) — on a patch declaring ``apron_tier``
    # it is judged at the HARD cap and tallied against the PREFERRED cap
    # (``_APRON_PREF_STATS``, the same figure as the within-shape pairs')
    tier_hard = tier_pref = None
    if apron_tier and apron_tier.get("max") is not None \
            and apron_tier.get("preferred") is not None:
        tier_hard, tier_pref = float(apron_tier["max"]), float(apron_tier["preferred"])
        cap = tier_hard

    def _rings(roles):
        out = []
        for idx, w in enumerate(ways):
            if w.tags.get("role") not in roles:
                continue
            ring = (w.nids[:-1] if len(w.nids) > 1 and w.nids[0] == w.nids[-1]
                    else w.nids)
            pts, elevs, nids = [], [], []
            for k, nid in enumerate(ring):
                if nid not in nodes:
                    continue
                pts.append(ll_to_m(*nodes[nid]))
                elevs.append(w.elevs[k] if k < len(w.elevs) else None)
                nids.append(nid)
            if len(pts) < 3:
                continue
            try:
                poly = Polygon(pts)
            except Exception:                              # pragma: no cover
                continue
            if poly.is_empty:
                continue
            out.append((idx, pts, elevs, nids, poly))
        return out

    pads = _rings({"building"})
    soft = _rings(set(_NEAR_MISS_FRONTAGE_SOFT_ROLES))
    if not pads or not soft:
        return []
    _tol = float(SHARED_VERTEX_TOL_M)
    # THE PAD'S HOLES (see the docstring): per pad, its hole rings in metres
    # and, per hole, the ring vertices an emitted node witnesses (x, y, z).
    pad_holes: Dict[int, List[List[Tuple[float, float]]]] = {}
    hole_nodes: Dict[int, List[List[Tuple[float, float, float]]]] = {}
    if face_holes_m:
        zgrid: Dict[Tuple[int, int], List[Tuple[float, float, float]]] = \
            defaultdict(list)
        for w in list(ways) + list(feature_ways or ()):
            for k, nid in enumerate(w.nids):
                if nid not in nodes or k >= len(w.elevs) or w.elevs[k] is None:
                    continue
                x, y = ll_to_m(*nodes[nid])
                zgrid[(int(math.floor(x / _tol)),
                       int(math.floor(y / _tol)))].append((x, y, float(w.elevs[k])))

        def _z_at(x: float, y: float) -> Optional[float]:
            cx, cy = int(math.floor(x / _tol)), int(math.floor(y / _tol))
            best = None
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for (qx, qy, qz) in zgrid.get((cx + dx, cy + dy), ()):
                        dd = math.hypot(qx - x, qy - y)
                        if dd <= _tol and (best is None or dd < best[0]):
                            best = (dd, qz)
            return None if best is None else best[1]

        for pi, (p_idx, p_pts, _e, _n, p_poly) in enumerate(pads):
            rings = [[(float(x), float(y)) for (x, y) in h]
                     for h in (face_holes_m.get(
                         str(ways[p_idx].tags.get("shapeID"))) or ())
                     if len(h) >= 3]
            if not rings:
                continue
            try:
                poly = Polygon(p_pts, rings)
                if not poly.is_valid:
                    poly = poly.buffer(0)
            except Exception:                              # pragma: no cover
                continue
            if poly.is_empty:
                continue
            pads[pi] = (p_idx, p_pts, _e, _n, poly)
            pad_holes[pi] = rings
            hole_nodes[pi] = [[(x, y, zz) for (x, y) in h
                               for zz in (_z_at(x, y),) if zz is not None]
                              for h in rings]
    # CANONICAL IDENTITY, POSITIONALLY.  The emitter's "unshared with the pad"
    # test is over ``layout.canonical_points``, which INTERNS within
    # ``SHARED_VERTEX_TOL_M`` (0.5 m) — that radius IS the one canonical
    # identity.  Matching on OSM node id alone would be wrong in exactly the
    # dangerous direction: a welded corner can ship as two distinct ids at one
    # coordinate (the whole reason a ``stacked_nodes`` family exists), and this
    # check would then judge a reconciled corner as a near miss.  A 0.5 m grid
    # of every pad ring node answers both scopes: shared with THIS pad (the
    # edge test) and shared with ANY pad (the seated-node skip — on the emitted
    # patch, "carries a building seat" is exactly "is a pad ring node").
    # Note the SPJC type specimen survives by design: its 0.68 m source offset
    # is outside 0.5 m, so no vertex is canonically shared and the law binds.
    pad_grid: Dict[Tuple[int, int], List[Tuple[float, float, int]]] = \
        defaultdict(list)
    for (pi, (_i, p_pts, _e, _n, _poly)) in enumerate(pads):
        for (px, py) in list(p_pts) + [q for h in pad_holes.get(pi, ())
                                       for q in h]:
            pad_grid[(int(math.floor(px / _tol)),
                      int(math.floor(py / _tol)))].append((px, py, pi))

    def _canonical_pads(x: float, y: float) -> set:
        """Pad indices with a ring node canonically identical to ``(x, y)``."""
        cx, cy = int(math.floor(x / _tol)), int(math.floor(y / _tol))
        hit = set()
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for (px, py, pi) in pad_grid.get((cx + dx, cy + dy), ()):
                    if math.hypot(px - x, py - y) <= _tol:
                        hit.add(pi)
        return hit

    tree = STRtree([p[4] for p in pads])

    out: List[Violation] = []
    for (s_idx, s_pts, s_elevs, s_nids, s_poly) in soft:
        try:
            cand = tree.query(s_poly, predicate="dwithin", distance=near_m)
        except Exception:                                  # pragma: no cover
            continue
        n = len(s_pts)
        canon = [_canonical_pads(px, py) for (px, py) in s_pts]
        for pi in cand:
            (p_idx, p_pts, p_elevs, p_nids, p_poly) = pads[int(pi)]
            fired: set = set()
            for a in range(n):
                b = (a + 1) % n
                # A pad-SHARED endpoint means identity already reconciles that
                # corner (weld / stitch / seat anchor) and the edge
                # legitimately grades away from the seat — not a near miss.
                if int(pi) in canon[a] or int(pi) in canon[b]:
                    continue
                try:
                    if LineString([s_pts[a], s_pts[b]]).distance(p_poly) \
                            > near_m:
                        continue
                except Exception:                          # pragma: no cover
                    continue
                for e in (a, b):
                    if canon[e] or e in fired:
                        continue        # a seated pad node / already judged
                    fired.add(e)
                    ez = s_elevs[e]
                    if ez is None:
                        continue
                    x, y = s_pts[e]
                    try:
                        d = float(p_poly.distance(Point(x, y)))
                    except Exception:                      # pragma: no cover
                        continue
                    # the witnesses: a vertex INSIDE a hole reads that
                    # hole's ring; any other reads the outer ring and the
                    # hole rings (every ring of the pad it can touch)
                    wit = None
                    for hi, h in enumerate(pad_holes.get(int(pi), ())):
                        try:
                            if Polygon(h).contains(Point(x, y)):
                                wit = list(hole_nodes[int(pi)][hi])
                                break
                        except Exception:                  # pragma: no cover
                            continue
                    if wit is None:
                        wit = [(p_pts[k][0], p_pts[k][1], p_elevs[k])
                               for k in range(len(p_pts))
                               if p_elevs[k] is not None]
                        for hn in hole_nodes.get(int(pi), ()):
                            wit.extend(hn)
                    if not wit:
                        continue
                    wx, wy, pz = min(wit, key=lambda q: ((q[0] - x) ** 2
                                                         + (q[1] - y) ** 2))
                    de = abs(float(ez) - float(pz))
                    if tier_hard is not None:
                        budget = tier_hard * d
                        st = _APRON_PREF_STATS
                        if not st:
                            st.update({"preferred": tier_pref, "max": tier_hard, "rows": 0,
                                       "over_preference": 0, "max_grade": 0.0, "faces": {}})
                        sid = str(ways[s_idx].tags.get("shapeID") or ways[s_idx].wid)
                        f = st["faces"].setdefault(
                            sid, {"rows": 0, "over_preference": 0, "max_grade": 0.0})
                        g = max(0.0, de - ELEV_ROUNDING_NOISE_M) / d if d > 1e-9 else 0.0
                        f["rows"] += 1
                        st["rows"] += 1
                        if de > (tier_pref + GRADE_MATERIALITY) * d + ELEV_ROUNDING_NOISE_M:
                            f["over_preference"] += 1
                            st["over_preference"] += 1
                        f["max_grade"] = max(f["max_grade"], round(g, 6))
                        st["max_grade"] = max(st["max_grade"], round(g, 6))
                    else:
                        budget = _near_miss_frontage_budget(d)
                    if terrace_joints_m:
                        budget += _terrace_step_allowance(
                            terrace_joints_m, x, y, wx, wy)
                    if de <= budget + ELEV_ROUNDING_NOISE_M:
                        continue
                    grade = (de / d) if d > 1e-9 else float("inf")
                    out.append(Violation(
                        grade_pct=grade * 100,
                        excess_pct=(grade - cap) * 100,
                        distance_m=d,
                        de_m=de,
                        way_a=ways[s_idx],
                        way_b=ways[p_idx],
                        pt_a=(x, y), pt_b=(wx, wy),
                        elev_a=float(ez), elev_b=float(pz)))
    out.sort(key=lambda v: -v.de_m)
    return out


# ── ONE WALL, ONE ALLOWANCE (spec lemd-rim-and-stations Amendment 2,
# 2026-08-28) ────────────────────────────────────────────────────────
# Two declared-step readers can now speak about the SAME contact: the
# joint register (``terrace_joints``, which the basin emitter publishes
# its pan↔rim WALL into) and the facility's own declared floor→rim drop
# (``basin_facilities``).  Summing them would hand one wall twice its
# height in allowance — a trench born a metre too deep would go unseen,
# which is precisely what the declared-step law exists to prevent.
#
# So the two are MAX'd, never added: the wall is one designed step, and
# the allowance is the largest thing DECLARED about it.  Strictly
# stricter than the sum, so this can only ever ADD rows, never blind
# one; a contact only one reader knows about is unchanged.
def _declared_step_allowance(terrace_joints_m, basin_declared,
                             xa, ya, xb, yb, way_a, way_b,
                             elev_a: float, elev_b: float) -> float:
    joint = (_terrace_step_allowance(terrace_joints_m, xa, ya, xb, yb)
             if terrace_joints_m else 0.0)
    facility = (_basin_declared_drop(basin_declared, way_a, way_b,
                                     elev_a, elev_b)
                if basin_declared else 0.0)
    return joint if joint >= facility else facility


def _check_vertex_to_edge_step(
    vertices: List[Vertex],
    edges: List[Edge],
    ways: List[Way],
    edge_search_m: float,
    edge_step_m: float,
    contact_tol_m: Optional[float] = None,
    pair_ok=None,
    terrace_joints_m: Optional[list] = None,
    basin_declared: Optional[list] = None,
) -> List[EdgeStep]:
    """For each vertex, find the closest edge of ANY OTHER way
    within ``edge_search_m``.  Project the vertex onto the edge,
    compute interpolated elevation along the edge at that point,
    and report a violation if the vertex's own elevation differs
    by more than ``edge_step_m``.

    ``contact_tol_m`` (default ``_STEP_CONTACT_TOL_M``): a vertex is
    treated as touching the edge only when its perpendicular distance is
    within this bound — beyond it the two shapes are gapped and a height
    difference is allowed.  ``pair_ok(way_v, way_e) -> bool`` (default
    None = allow all): an extra predicate to restrict the pairs checked
    (e.g. the airside-only mid-edge gate); the standard role/groundside
    skips still apply on top of it."""
    ctol = _STEP_CONTACT_TOL_M if contact_tol_m is None else contact_tol_m
    out: List[EdgeStep] = []
    cell = max(edge_search_m, 1.0)
    edge_grid = _bucket_edges(edges, cell)
    for v in vertices:
        if v.elev is None:
            continue
        way_v = ways[v.way_idx]
        if _role_grade_limit(way_v, 1.0) is None:
            continue  # vertex's role is on the skip-list
        cx = int(math.floor(v.x / cell))
        cy = int(math.floor(v.y / cell))
        best_d2 = edge_search_m * edge_search_m
        best: Optional[Tuple[Edge, float, float, float]] = None
        for dcx in (-1, 0, 1):
            for dcy in (-1, 0, 1):
                bucket = edge_grid.get((cx + dcx, cy + dcy))
                if not bucket:
                    continue
                for e_idx in bucket:
                    e = edges[e_idx]
                    if e.way_idx == v.way_idx:
                        continue
                    way_e = ways[e.way_idx]
                    if _role_grade_limit(way_e, 1.0) is None:
                        continue  # edge's role is on the skip-list
                    if _airside_groundside_pair(way_v, way_e):
                        continue  # wall-separated boundary — step by design
                    if pair_ok is not None and not pair_ok(way_v, way_e):
                        continue  # caller's pair restriction (airside gate)
                    ax, ay = e.a
                    bx, by = e.b
                    dx = bx - ax
                    dy = by - ay
                    seg2 = dx * dx + dy * dy
                    if seg2 < 0.04:
                        continue
                    t = ((v.x - ax) * dx + (v.y - ay) * dy) / seg2
                    if t < 0.0:
                        t = 0.0
                    elif t > 1.0:
                        t = 1.0
                    px = ax + t * dx
                    py = ay + t * dy
                    d2 = (v.x - px) * (v.x - px) + (v.y - py) * (v.y - py)
                    if d2 < best_d2:
                        best_d2 = d2
                        best = (e, t, px, py)
        if best is None:
            continue
        if best_d2 > ctol * ctol:
            continue  # gap, not a shared edge — height difference allowed
        e, t, px, py = best
        e_proj = e.ea + t * (e.eb - e.ea)
        step = abs(v.elev - e_proj)
        # APRON TERRACE LOCKSTEP.  The apron is split into PANELS before
        # the solve, so a declared joint shows up here as a CROSS-SHAPE
        # pair 0.6 m apart (the two panels' edges, with the wall band
        # between them) — lawful declared geometry, not a defect.  The allowance is the DECLARED step of
        # the joint the pair straddles: the identical population, and the
        # identical number, the solver was bound to.  A pair crossing no
        # joint is untouched, so a gate-off patch reads exactly as before.
        allow_step = edge_step_m + _declared_step_allowance(
            terrace_joints_m, basin_declared,
            v.x, v.y, px, py, way_v, ways[e.way_idx], v.elev, e_proj)
        if step > allow_step + 1e-5:
            out.append(EdgeStep(
                step_m=step,
                distance_m=math.sqrt(best_d2),
                way_v=ways[v.way_idx],
                way_e=ways[e.way_idx],
                vert_pt=(v.x, v.y),
                proj_pt=(px, py),
                elev_v=v.elev,
                elev_proj=e_proj))
    return out


def _check_edge_midpoint_step(
    edges: List[Edge],
    ways: List[Way],
    edge_search_m: float,
    edge_step_m: float,
    samples_per_edge: int = 5,
    contact_tol_m: Optional[float] = None,
    pair_ok=None,
    terrace_joints_m: Optional[list] = None,
    basin_declared: Optional[list] = None,
) -> List[EdgeStep]:
    """For every edge, sample at ``samples_per_edge`` points
    (including the midpoint), compute the edge's interpolated
    elevation at that sample, then find the closest edge of any
    OTHER way and compare its interpolated elevation at the
    projected point.

    This catches the "two parallel edges drift apart in elevation"
    case that vertex-only checks miss: endpoints may agree but a
    mid-edge sample can still have a visible step if the two
    edges aren't exactly coincident (e.g. a junction edge running
    0.3 m alongside a sloped rect's long edge, with the junction's
    other endpoint dragging the midpoint elevation off the rect's
    slope at that point).

    ``contact_tol_m`` / ``pair_ok`` mirror ``_check_vertex_to_edge_step``:
    override the touch tolerance and restrict the checked pairs (the
    airside-only mid-edge gate uses a wider tolerance so a wedge whose
    steep edge runs ~1 m from the neighbour is still caught).
    """
    ctol = _STEP_CONTACT_TOL_M if contact_tol_m is None else contact_tol_m
    out: List[EdgeStep] = []
    cell = max(edge_search_m, 1.0)
    edge_grid = _bucket_edges(edges, cell)
    for e1 in edges:
        way_e1 = ways[e1.way_idx]
        if _role_grade_limit(way_e1, 1.0) is None:
            continue  # this edge's role is on the skip-list
        ax, ay = e1.a
        bx, by = e1.b
        dx = bx - ax
        dy = by - ay
        seg_len = math.hypot(dx, dy)
        if seg_len < 1.0:
            continue
        # Sample at interior t = 1/(N+1), 2/(N+1), ... N/(N+1).
        for k in range(1, samples_per_edge + 1):
            t = k / (samples_per_edge + 1)
            sx = ax + t * dx
            sy = ay + t * dy
            s_elev = e1.ea + t * (e1.eb - e1.ea)
            # Find closest OTHER-way edge to this sample.
            cx = int(math.floor(sx / cell))
            cy = int(math.floor(sy / cell))
            best_d2 = edge_search_m * edge_search_m
            best: Optional[Tuple[Edge, float, float, float]] = None
            for dcx in (-1, 0, 1):
                for dcy in (-1, 0, 1):
                    bucket = edge_grid.get((cx + dcx, cy + dcy))
                    if not bucket:
                        continue
                    for e2_idx in bucket:
                        e2 = edges[e2_idx]
                        if e2.way_idx == e1.way_idx:
                            continue
                        way_e2 = ways[e2.way_idx]
                        if _role_grade_limit(way_e2, 1.0) is None:
                            continue  # other edge's role on skip-list
                        if _airside_groundside_pair(way_e1, way_e2):
                            continue  # wall-separated boundary — step by design
                        if pair_ok is not None and not pair_ok(way_e1, way_e2):
                            continue  # caller's pair restriction (airside gate)
                        e2ax, e2ay = e2.a
                        e2bx, e2by = e2.b
                        e2dx = e2bx - e2ax
                        e2dy = e2by - e2ay
                        e2seg2 = e2dx * e2dx + e2dy * e2dy
                        if e2seg2 < 0.04:
                            continue
                        tt = ((sx - e2ax) * e2dx
                              + (sy - e2ay) * e2dy) / e2seg2
                        if tt < 0.0:
                            tt = 0.0
                        elif tt > 1.0:
                            tt = 1.0
                        px = e2ax + tt * e2dx
                        py = e2ay + tt * e2dy
                        d2 = (sx - px) * (sx - px) + (sy - py) * (sy - py)
                        if d2 < best_d2:
                            best_d2 = d2
                            best = (e2, tt, px, py)
            if best is None:
                continue
            if best_d2 > ctol * ctol:
                continue  # gap, not a shared edge — height difference allowed
            e2, tt, px, py = best
            e2_elev = e2.ea + tt * (e2.eb - e2.ea)
            step = abs(s_elev - e2_elev)
            # APRON TERRACE LOCKSTEP (see ``_check_vertex_to_edge_step``):
            # after the pre-solve split a declared joint is a cross-shape
            # pair 0.6 m apart, and its DECLARED step is the allowance.
            allow_step = edge_step_m + _declared_step_allowance(
                terrace_joints_m, basin_declared, sx, sy, px, py,
                way_e1, ways[e2.way_idx], s_elev, e2_elev)
            if step > allow_step + 1e-5:
                out.append(EdgeStep(
                    step_m=step,
                    distance_m=math.sqrt(best_d2),
                    way_v=ways[e1.way_idx],
                    way_e=ways[e2.way_idx],
                    vert_pt=(sx, sy),
                    proj_pt=(px, py),
                    elev_v=s_elev,
                    elev_proj=e2_elev))
    return out


# ── Reporting ───────────────────────────────────────────────────

def _label(w: Way) -> str:
    base = f"{w.role or '?'}/{w.ref or w.wid}"
    sid = w.tags.get("shapeID")
    return f"{base} [#{sid}]" if sid else base


def _print_violations(title: str, vios: List[Violation], top_n: int):
    n = len(vios)
    print(f"\n{title}: {n} violation{'s' if n != 1 else ''}")
    if not vios:
        return
    vios.sort(key=lambda v: -v.grade_pct)
    print(f"  worst {min(top_n, n)}:")
    for v in vios[:top_n]:
        print(f"    {v.grade_pct:6.2f}% (excess {v.excess_pct:+5.2f}%) "
              f"d={v.distance_m:6.2f}m |de|={v.de_m:5.2f}m  "
              f"{_label(v.way_a)} ({v.elev_a:.1f}) -> "
              f"{_label(v.way_b)} ({v.elev_b:.1f})")
    # Bucket distribution by excess.
    band_caps = [0.5, 1.0, 2.0, 5.0]
    band_counts = [0] * (len(band_caps) + 1)
    for v in vios:
        for bi, cap in enumerate(band_caps):
            if v.excess_pct < cap:
                band_counts[bi] += 1
                break
        else:
            band_counts[-1] += 1
    print("  excess distribution:")
    last = 0.0
    for bi, cap in enumerate(band_caps):
        print(f"    {last:.1f} → {cap:.1f}% over: {band_counts[bi]}")
        last = cap
    print(f"    {last:.1f}% → ∞ over: {band_counts[-1]}")


def _print_steps(title: str, steps: List[EdgeStep], top_n: int,
                 step_threshold_m: float):
    n = len(steps)
    print(f"\n{title}: {n} step{'s' if n != 1 else ''} > {step_threshold_m}m")
    if not steps:
        return
    steps.sort(key=lambda s: -s.step_m)
    print(f"  worst {min(top_n, n)}:")
    for s in steps[:top_n]:
        print(f"    step={s.step_m:5.2f}m  d={s.distance_m:5.2f}m  "
              f"vert={_label(s.way_v)} ({s.elev_v:.1f}) -> "
              f"edge={_label(s.way_e)} (proj {s.elev_proj:.1f})")


def _check_spine_curvature(ways, nodes, ll_to_m, taxi_axes,
                           noise_m: float = 0.03,
                           min_seg_m: float = 5.0):
    """Grade-CHANGE rate along each taxi axis' emitted profile —
    ``|g2 − g1| ≤ TAXIWAY_MAX_GRADE_CHANGE_PER_M·(L1+L2)/2`` plus a
    2-decimal-emit noise allowance ``noise_m·(1/L1 + 1/L2)`` (on short
    segments rounding alone swamps the rate; the rule is meaningful at
    vertical-curve scale).  The SAME constant the solver's
    ``_fair_spine_chains`` enforces.  Returns ``(count, worst_excess)``.
    """
    try:
        from auto_patch.config import TAXIWAY_MAX_GRADE_CHANGE_PER_M
    except Exception:                                  # pragma: no cover
        return 0, 0.0
    k_rate = TAXIWAY_MAX_GRADE_CHANGE_PER_M
    _AIR = {"apron", "junction", "service_junction", "runway",
            "runway_crossing", "primary_parallel", "secondary_parallel",
            "stub", "cross_connector"}
    # emitted airside vertices with elevation, deduped by position
    pts = {}
    for w in ways:
        if w.tags.get("role") not in _AIR:
            continue
        ring = (w.nids[:-1] if len(w.nids) > 1 and w.nids[0] == w.nids[-1]
                else w.nids)
        for k, nid in enumerate(ring):
            if nid not in nodes or k >= len(w.elevs):
                continue
            e = w.elevs[k]
            if e is None:
                continue
            lat, lon = nodes[nid]
            x, y = ll_to_m(lat, lon)
            pts[(round(x, 1), round(y, 1))] = (x, y, float(e))
    pt_list = list(pts.values())
    n_kinks = 0
    worst = 0.0
    for entry in taxi_axes:
        poly = entry[0]
        if len(poly) < 2:
            continue
        # cumulative arc + per-point projection onto the axis
        arcs = [0.0]
        for i in range(1, len(poly)):
            arcs.append(arcs[-1] + math.hypot(poly[i][0] - poly[i - 1][0],
                                              poly[i][1] - poly[i - 1][1]))
        on_axis = []
        for (x, y, e) in pt_list:
            best_d = 0.6
            best_arc = None
            for i in range(len(poly) - 1):
                x1, y1 = poly[i]
                x2, y2 = poly[i + 1]
                dx, dy = x2 - x1, y2 - y1
                seg2 = dx * dx + dy * dy
                if seg2 < 1e-9:
                    continue
                t = ((x - x1) * dx + (y - y1) * dy) / seg2
                t = min(1.0, max(0.0, t))
                px, py = x1 + t * dx, y1 + t * dy
                d = math.hypot(x - px, y - py)
                if d < best_d:
                    best_d = d
                    best_arc = arcs[i] + t * math.sqrt(seg2)
            if best_arc is not None:
                on_axis.append((best_arc, e))
        if len(on_axis) < 3:
            continue
        on_axis.sort()
        # dedupe coincident arc positions
        prof = []
        for (a, e) in on_axis:
            if prof and a - prof[-1][0] < 0.5:
                continue
            prof.append((a, e))
        for t in range(1, len(prof) - 1):
            l1 = prof[t][0] - prof[t - 1][0]
            l2 = prof[t + 1][0] - prof[t][0]
            if l1 < min_seg_m or l2 < min_seg_m:
                continue
            g1 = (prof[t][1] - prof[t - 1][1]) / l1
            g2 = (prof[t + 1][1] - prof[t][1]) / l2
            allowance = (k_rate * 0.5 * (l1 + l2)
                         + noise_m * (1.0 / l1 + 1.0 / l2))
            ex = abs(g2 - g1) - allowance
            if ex > 0:
                n_kinks += 1
                rate_ex = ex / (0.5 * (l1 + l2))
                if rate_ex > worst:
                    worst = rate_ex
    return n_kinks, worst


# ── Main ────────────────────────────────────────────────────────

# ══════════════════════════════════════════════════════════════════════
# THE LAW FAMILY REGISTER — the census contract
# ══════════════════════════════════════════════════════════════════════
# Every violation family ``run_checks`` produces, in the exact order it
# concatenates them.  This register exists because per-lane census
# wrappers kept enumerating families BY HAND and kept missing some (one
# lane's private wrapper counted 12 of them and reported 9; another
# omitted ``terrace_joints_ll`` outright).  A hand-written family list is
# a frame error waiting to happen, so ``run_checks`` now fills
# ``family_out`` itself and ``tests/test_harness.py`` asserts that the
# register, the signature and the returned rows agree.
#
# Each entry: (key, human title, bucket) where bucket names which of the
# three returned lists the rows land in ("within" / "cross" / "steps").
# A NEW check added to ``run_checks`` MUST be added here in its emission
# position — the twin fails otherwise.
LAW_FAMILIES: Tuple[Tuple[str, str, str], ...] = (
    ("within_shape", "WITHIN-SHAPE vertex-pair grade", "within"),
    # THE ROAD CROSS-SECTION (owner ruling RULINGS 2026-08-25g, "ROADS ARE
    # LATERALLY FLAT").  Emitted immediately after ``within_shape``
    # because it is the same pair walk: a road ring's pairs partition by
    # angle to the ring axis, the ALONG ones staying in ``within_shape``
    # at the chord cap and the ACROSS ones landing here at the road's
    # transverse limit.  One pair, one family, never both.
    ("road_cross_section", "ROAD CROSS-SECTION (lateral) grade", "within"),
    # THE TAXI SHORT-PAIR BOX (RULINGS 2026-09-06q (1) / 06s): the same
    # pair walk again — a taxi-family pair under ``withdrawn_chord_min_m``
    # priced as ``cL·|Δs| + cT·|Δt|`` against the nearest published
    # stretch axis (``_StretchBox``) lands HERE, never in ``within_shape``:
    # generator law on v2 (``constraints.taxi.taxi_box``), read in
    # lockstep by ``auto_patch_v2.verify.within.taxi_box``.
    (TAXI_BOX_FAMILY, "TAXI SHORT-PAIR BOX (pairs under withdrawn_chord_min_m vs cL*|ds| + cT*|dt|)", "within"),
    ("plane_gradient", "PLANE GRADIENT (triangle surface)", "within"),
    ("runway_end_skirt", "RUNWAY-END PROFILE (the ground beyond a runway end, RULINGS 2026-10-12q)", "within"),
    ("terrace_joint_route", "APRON TERRACE JOINT crossing a taxi ROUTE",
     "within"),
    ("terrace_joint_strip", "APRON TERRACE JOINT inside a RUNWAY STRIP",
     "within"),
    ("terrace_actual_step", "APRON TERRACE ACTUAL step past its DECLARED step",
     "within"),
    ("basin_floor_declaration",
     "BASIN FACILITY floor DISAGREES with its own body depth", "within"),
    *_fam_pad_cluster_mismatch.LAW_FAMILY_ROWS,
    # §16g (10) (6) THE PAD WELDS TO THE AIRSIDE (owner RULINGS
    # 2026-09-14ai).  Computed FROM THE PATCH (node identity), not
    # declared: the shared-edge population is recoverable from the
    # emitted rings, so no sidecar key is needed.
    ("pad_airside_weld",
     "PAD SHARING AN EDGE WITH AIRSIDE pulled OUT OF PLANE at that edge",
     "within"),
    *_fam_pad_airside_renode.LAW_FAMILY_ROWS,
    *_fam_jetway_strip.LAW_FAMILY_ROWS,
    *_fam_frontage_level.LAW_FAMILY_ROWS,
    *_fam_unit_platform.LAW_FAMILY_ROWS,
    *_fam_pad_frontage.LAW_FAMILY_ROWS,
    *_fam_hard_conflict.LAW_FAMILY_ROWS,
    *_fam_eat_ceiling.LAW_FAMILY_ROWS,
    *_fam_seam_residual.LAW_FAMILY_ROWS,
    ("bank_across_seam",
     "BANK FOOT node INSIDE a tile-seam band (no bank along a seam)",
     "within"),
    # §34 (10) THE ROAD MARGIN IS GENERAL (owner RULINGS 2026-09-14bd;
    # spec §34 (10)).  A ramp ends at the road's TRUE edge, so a ramp
    # vertex INSIDE a road ribbon is a cut lane — CRITICAL, presence.
    ("ramp_in_road",
     "RAMP vertex INSIDE a road ribbon (the road margin is general)",
     "within"),
    # THE UNIVERSAL PAVEMENT CAP (owner RULINGS 2026-09-29ac, #105): the
    # road cap is the fallback ceiling of every pavement class — REPORT.
    ("pavement_over_road_cap",
     "PAVEMENT pair steeper than the ROAD cap (the universal fallback)",
     "within"),
    # §33 (6) THE PACK'S STRUCTURE OBJECTS ARE THE CUT GEOMETRY (owner
    # RULINGS 2026-09-15e/15g; spec §33 (6)).  Sidecar-declared like
    # ``shore_edges``: ``object_cuts`` = the object's own wall line and
    # its AUTHORED floor, so the law and its instrument read ONE reading
    # of the pack.
    ("object_cut_offset",
     "EMITTED cut vertex OUTSIDE its object's wall line (§33 (6))",
     "within"),
    ("object_cut_depth",
     "EMITTED cut floor OFF the object's AUTHORED floor plate (§33 (6))",
     "within"),
    # §34 (5) (b) THE COVERED EXTENT INCLUDES THE STRIP (Fable
    # 2026-09-15; RULINGS 2026-09-15h; owner 15e item 7).  The sibling of
    # ``ramp_in_road`` on the AIRSIDE: a ramp vertex inside the graded
    # strip of the runway or taxiway it passes under is a trench in the
    # ground an aircraft runs out onto — CRITICAL, presence.
    ("ramp_in_strip",
     "RAMP vertex INSIDE a runway/taxiway GRADED STRIP (the covered "
     "extent spans the strip)",
     "within"),
    # §39 (2) THE HAIRLINE LAW (owner RULINGS 2026-09-13bk; spec §39).
    # Sidecar-declared like ``seam_residual``: ``shore_edges`` = the tile's
    # FOREIGN water edges as ``[lat1, lon1, lat2, lon2]``, the same witness
    # the emitter's shore weld ran against.  A LOAD-TIME and TEXTURE
    # defect, not a height — CRITICAL unconditionally.
    ("hairline_pair",
     "EMITTED EDGE laid BESIDE a foreign constrained edge (the hairline)",
     "within"),
    *_fam_road_coverage_join.LAW_FAMILY_ROWS,
    *_fam_deck_end_flush.LAW_FAMILY_ROWS,
    *_fam_pack_bridge.LAW_FAMILY_ROWS,
    *_fam_deck_pinch.LAW_FAMILY_ROWS,
    *_fam_wall_face.LAW_FAMILY_ROWS,
    # §37 (11) (5) THE SEA WALL (owner RULINGS 2026-09-15f item 2): the
    # emitted edges standing ON the declared shore, named with their
    # drop, level and length.  Reported, NEVER adjudicated — a wall is
    # the law here (``SEA_WALL_OUT_OF_SCOPE``), and the same reading
    # takes the matching ``strip_seam_tear`` / ``adjacent_ground_step``
    # rows out of the acceptance count.
    ("sea_wall",
     "SEA WALL (a pavement or quay edge standing ON the shore)",
     "within"),
    ("adjacent_ground_tear", "ADJACENT-GROUND graded-strip TEAR", "within"),
    # spec §34 (4): the WITHIN-FACE welded step on a v2 adjacent-ground
    # face — the reading no family had (``_check_adjacent_ground_steps``).
    (ADJACENT_GROUND_STEP_FAMILY,
     "ADJACENT-GROUND within-face welded STEP", "within"),
    ("strip_seam_tear", "ADJACENT-GROUND strip SEAM tear", "within"),
    # THE RUNWAY-EDGE TIE (RULINGS 2026-09-06p (1)/(3)): every vertex of
    # any role abeam a runway edge within the strip's zone-2 half width,
    # read GEOMETRICALLY against the edge foot at the strip transverse
    # bound — keyed on v2's ``adjacent_ground:*`` refs (``_check_runway_
    # edge_tie``); the v2 verify's family of the same key.
    ("strip_transverse", "RUNWAY-EDGE TIE (any vertex abeam a runway edge)", "within"),
    # spec §41 (2): an adjacent-ground zone strip standing on aircraft
    # pavement — an AREA row (``de_m`` is m²), read in the SOLID frame
    # (``_check_zone_on_pavement``).
    (ZONE_ON_PAVEMENT_FAMILY,
     "ADJACENT-GROUND zone strip STANDING ON pavement", "within"),
    # issue #97 M1: the stand-off strip a zone band is cut back from a
    # groundside road by (``zones.toml groundside_cutback_m``) — the
    # terrace across it, REPORT-ONLY until Q-97 rules its intent.
    (GROUNDSIDE_CUTBACK_FAMILY,
     "GROUNDSIDE CUT-BACK strip terrace (road <-> zone/airside across the "
     "stand-off)", "within"),
    ("transverse", "TRANSVERSE (cross-corridor) grade", "within"),
    ("drainage_spine", "DRAINAGE SPINE at or above its LOWER pavement",
     "within"),
    ("apron_lattice_membrane",
     "APRON LATTICE MEMBRANE pair over the apron's own budget", "within"),
    # THE AIRSIDE NO-STEP LAW (owner ruling RULINGS 2026-08-27, "NO
    # STEPS IN AIRSIDE PAVEMENT"; spec ``airside-no-step-law-spec.md``
    # §1.6).  ONE family carrying both of the ruling's bounds: the §1.1
    # LOCAL DIRECT-DISTANCE grade rows (priced against the solve's own
    # sidecar publication) and the §1.2 RATE-OF-CHANGE rows (the
    # strip_arc machinery extended to the membrane's own polylines).
    # They are one law — the ruling states them as a pair, "the
    # runway-style grade + curvature pair, applied to ALL airside
    # pavement" — and the census line reports the two terms' counts
    # separately so an A/B can still read them apart.  Emitted directly
    # after ``apron_lattice_membrane`` because it is the same membrane
    # seen at direct distance.
    ("airside_no_step",
     "AIRSIDE NO-STEP (direct-distance grade + rate of change)", "within"),
    ("lateral_contiguity", "LATERAL CONTIGUITY (road vs strictest class)",
     "within"),
    ("strip_longitudinal", "STRIP ABEAM-LONGITUDINAL grade", "within"),
    ("strip_arc", "STRIP LONGITUDINAL grade-CHANGE rate", "within"),
    ("resa_transverse", "RESA / END-CORRIDOR TRANSVERSE grade", "within"),
    ("raoa", "RAOA grade-change rate (ICAO only)", "within"),
    ("drainage_minimum", "SURFACE FLATTER than its drainage minimum",
     "within"),
    ("runway_crown", "RUNWAY CROWN below its DECLARED drop", "within"),
    ("wall_in_runway_strip", "RETAINING WALL inside a RUNWAY STRIP", "within"),
    # THE OPEN CHANNEL (spec §45; owner RULINGS 2026-09-15i).  Both
    # families judge the emitted surface against the channel's OWN
    # published record (`channel_facilities`): the floor against the
    # profile the generator pinned it at, and the crest against the
    # governed cell it edges — `crest = "design"`, never DEM(x, y).
    ("channel_floor_at_declaration",
     "CHANNEL FLOOR off its own declared profile", "within"),
    ("channel_crest_at_edge",
     "CHANNEL CREST off the governed cell it edges", "within"),
    ("stacked_nodes", "STACKED NODES (one coordinate, values disagree)",
     "within"),
    # THE SENTINEL FLOOR (RULINGS 2026-09-13, lane ``v2zerocrater``): an
    # emitted vertex far below the patch's own ground band is a SENTINEL —
    # a no-data value or a homogeneous least-squares block's 0.0 — not
    # geometry.  CRITICAL at any airport it touches, whatever mints it.
    ("sentinel_elevation",
     "SENTINEL ELEVATION (vertex far outside the patch's own ground band)",
     "within"),
    ("cross_shape", "CROSS-SHAPE proximity grade", "cross"),
    ("frontage_near_miss",
     "NEAR-MISS BUILDING FRONTAGE (pad ↔ soft pavement across a sliver)",
     "cross"),
    ("vertex_to_edge_step", "VERTEX-TO-EDGE step", "steps"),
    ("mid_edge_step", "MID-EDGE step", "steps"),
    # §40 (5) (4) A STEP BETWEEN TWO FACES OF THE RUNWAY FAMILY (Fable
    # 2026-09-15; owner RULINGS 2026-09-15az).  ``runway_transverse`` is
    # the CROWN reading — a vertex against the runway's own AXIS at its
    # lateral offset — so a pair 490 m off-axis is not a crown pair and
    # nothing priced a step between two faces of ONE role.  LEMD
    # 40.4613609,-3.5446852: 0.950 m over 1 m between two ``runway``
    # faces, every DEFECT family ZERO, seen only as ``mid_edge_step``.
    ("runway_step", "STEP between two faces of the RUNWAY FAMILY", "steps"),
)


# ══════════════════════════════════════════════════════════════════════
# THE STEP EXEMPTION REGISTER — one authority, every reader
# ══════════════════════════════════════════════════════════════════════
# A LAW EXEMPTION that lived as a hand-written closure in TWO report/gate
# files at once (``tools/harness/census.py`` and
# ``tests/test_pavement_grade.py``) — the census-wrapper defect class
# exactly: one law, two copies, and nothing asserting they agree.  It is
# registered here so both readers call ONE implementation and a change to
# the exemption cannot move one acceptance number without moving the
# other.
#
#: Exemption name -> the ruling that grants it.  A step row matching a
#: registered exemption is LAWFUL geometry, not a defect.
STEP_EXEMPTIONS: Dict[str, str] = {
    "building_to_building":
        "owner 2026-06-20: two adjacent terminal/hangar pads are "
        "independent FLAT surfaces and may legitimately sit at different "
        "floor levels with a facade/wall between them (SPJC building16 "
        "@30.9 abuts building30 @29.5 = a 1.4 m terminal-to-terminal step, "
        "correct in X-Plane).  A pad-vs-pavement step is still gated.",
    "base_plane_step":
        "owner RULINGS 2026-10-01f (base-profile spec §2 (3), issues "
        "#162/#163): ONE BUILDING whose base reads STEPPED mints one pad "
        "per BASE PLANE (`<unit>/p<k>`), with the object's OWN riser "
        "declared between them as a `base_step` terrace.  The owner's "
        "order: \"a building that has steps where part of it is at one "
        "level and another part is at a higher level ... create two pads "
        "with a cliff to match them\".  The pair is `building|building` "
        "and would already hold `building_to_building`, but it is a "
        "DIFFERENT lawful geometry — two planes of ONE unit at the "
        "object's own authored offset, not two independent floors — and "
        "is named separately so a report says which law applied and "
        "`terrace_actual_step` can price the EMITTED step against the "
        "DECLARED riser (30l (2)).",
}

#: The families ``step_exempt`` is defined over (the ``steps`` bucket).
STEP_EXEMPT_FAMILIES: Tuple[str, ...] = tuple(
    key for key, _title, bucket in LAW_FAMILIES if bucket == "steps")


def step_exempt(row) -> Optional[str]:
    """The NAME of the registered exemption this step row holds, else None.

    ``bool(step_exempt(row))`` is the predicate both the harness census and
    the acceptance gate filter with.  Returns the name rather than a bare
    bool so a report can say WHICH exemption applied without a second
    lookup table.

    Total where the two hand-written copies were partial: a row missing
    ``way_v``/``way_e`` returns None instead of raising.  Every ``EdgeStep``
    ``run_checks`` emits carries both, so the answer is identical on the
    measured population — see ``tests/test_census_instrument.py``.
    """
    way_v = getattr(row, "way_v", None)
    way_e = getattr(row, "way_e", None)
    if way_v is None or way_e is None:
        return None
    return _step_exemption_for(way_v, way_e)


def _step_exemption_for(way_a, way_b) -> Optional[str]:
    """The registered step exemption two WAYS' pair holds, else None —
    the ONE predicate behind ``step_exempt`` (the steps bucket) and
    ``pavement_over_road_cap``'s welded pairs (RULINGS 2026-09-30l (2))."""
    tags_a = getattr(way_a, "tags", None) or {}
    tags_b = getattr(way_b, "tags", None) or {}
    if (tags_a.get("role") == "building"
            and tags_b.get("role") == "building"):
        # base-profile spec §2 (3) / §3 C17: two PLANE PADS OF ONE UNIT
        # (`<unit>/p<k>`) hold the NAMED base-plane exemption; any other
        # building|building pair holds the 06-20 one.  Both are lawful —
        # the name is what lets a report say which, and nothing about the
        # VERDICT changes for a patch with no plane pads in it.
        a, b = _plane_pad_ref(tags_a.get("ref")), _plane_pad_ref(tags_b.get("ref"))
        if a is not None and b is not None and a[0] == b[0] and a[1] != b[1]:
            return "base_plane_step"
        return "building_to_building"
    return None


#: base-profile spec §2 (1): the plane-pad ref separator, quoted here
#: because a validator must not import solver state (the emitter's own
#: ONE site is ``model.planar.PLANE_SEP``, and
#: ``tests/test_harness.py`` twins the two spellings).
PLANE_PAD_SEP = "/p"

#: base-profile spec §2 (3): the ``terrace_joints`` ``kind`` of a riser
#: DECLARED between two plane pads of one unit — read by
#: ``terrace_actual_step`` exactly as ``pad_terrace`` is (the declared
#: step is the object's own authored riser).
BASE_STEP_JOINT_KIND = "base_step"


def _plane_pad_ref(ref) -> Optional[Tuple[str, int]]:
    """``(unit ref, plane index)`` of a plane-pad way ref, else None.
    Reads a block inside a plane pad (``<unit>/p1/b2``) as plane 1, the
    way ``model.planar.plane_of`` does."""
    if not ref:
        return None
    r = str(ref).split("#", 1)[0]
    i = r.rfind("/b")
    if i > 0 and r[i + 2:].isdigit():
        r = r[:i]
    i = r.rfind(PLANE_PAD_SEP)
    if i <= 0:
        return None
    tail = r[i + len(PLANE_PAD_SEP):]
    return (r[:i], int(tail)) if tail.isdigit() else None


# ══════════════════════════════════════════════════════════════════════
# VERSION-DEFERRED ADJUDICATION (owner ruling RULINGS d48bc0a)
# ══════════════════════════════════════════════════════════════════════
# INSTRUMENTS REPORT, THE LAW ADJUDICATES.  The owner deferred a named
# grade-law family to a later version; the census must keep MEASURING it
# (a silently dropped family is the census-wrapper defect) while the
# acceptance verdict must not be blocked by it.  Both halves are law:
#
#   RULINGS d48bc0a (2026-08-05, "Drainage scope for this version"):
#   runway crowns and pavement-edge (unpaved-area) drainage are IN;
#   INTERIOR PAVEMENT DRAINAGE GRADING — the FAA apron drainage-minimum
#   shaping, KCLT's 1,099-row family and its siblings — is
#   VERSION-DEFERRED: "the census still REPORTS the family (instruments
#   report), but the acceptance gate adjudicates it VERSION-DEFERRED with
#   this ruling as the citation … Flat-world zero is therefore: zero
#   adjudicated rows EXCLUDING the version-deferred classes, which appear
#   in every report under their own heading."
#
# Until this register existed, NO harness instrument implemented it (the
# c4tip battery subtracted the family BY HAND, and the oracle's
# ``compliance`` verdict tested instrument-zero — which the owner
# explicitly separated from law compliance on 2026-08-02).  This is the
# one place the deferral is spelled; ``harness/census.py`` and
# ``harness/oracle.py`` read it, and ``tests/test_harness.py`` asserts
# every key here is a registered family.
DEFERRED_ADJUDICATION_RULING = "d48bc0a"
VERSION_DEFERRED_FAMILIES: Dict[str, str] = {
    "drainage_minimum":
        "interior pavement drainage-minimum shaping — VERSION-DEFERRED by "
        "RULINGS d48bc0a (2026-08-05, 'Drainage scope for this version'); "
        "reported always, never adjudicated, never silently dropped",
}


# ══════════════════════════════════════════════════════════════════════
# THE RETIRED LAWS — a rule the owner WITHDREW, recorded not deleted
# ══════════════════════════════════════════════════════════════════════
#: A law that retires stops producing rows, and so does a walk that goes
#: blind — the output is the same zero either way.  This repo has now had
#: both inside ONE family within a week: §B3's groundside half lost 11,932
#: rows across the five baseline airports to a role migration (RULINGS
#: 2026-08-13b, the OTHH −639 census-blindness verdict) and then, once
#: restored and readable, was withdrawn by the owner (RULINGS 2026-08-14).
#: The register is the difference between those two zeros.
#:
#: Key -> what was withdrawn, by which ruling.  Unlike
#: ``VERSION_DEFERRED_FAMILIES`` these keys are NOT family keys: a retired
#: law may be one HALF of a family's domain, which is exactly the case
#: here — the family still runs, on aprons.  ``tests/test_harness.py``
#: asserts each entry's surfaces really are absent from the family's walk,
#: so a "retired" law that quietly kept firing fails.
RETIRED_LAW_RULING = "2026-08-14"
RETIRED_LAWS: Dict[str, dict] = {
    "drainage_minimum::groundside": {
        "family": "drainage_minimum",
        "roles": ("groundside_pavement", "service_road", "service_junction"),
        "why":
            "the PROVISIONAL 1.0 % landside drainage minimum (owner "
            "question 3, version-deferred by RULINGS d48bc0a, never "
            "adjudicated) — RETIRED by RULINGS 2026-08-14, \"DRAINAGE "
            "RULING SCOPE CLARIFIED\": what retires is \"ADDING drainage "
            "curvature (crown / minimum-slope requirements) to TAXIWAY and "
            "ROAD pavement surfaces; those may be flat for the sim\".  The "
            "APRON half of the family did NOT retire (FAA §5.9.1.1, a "
            "cited number), nor did the drainage SPINE in enclosed areas, "
            "the drainage slope on ADJACENT GROUND beside runways and "
            "taxiways, or the runway crown",
    },
}


#: OUT-OF-SCOPE ADJUDICATION CLASSES — rows the law never governed, as
#: opposed to rows a later version will govern (the version-deferred
#: register above).  Keyed by the ``out_of_scope`` stamp ``run_checks``
#: puts on the row.
OUT_OF_SCOPE_RULING = "2026-08-06 ONE graph"
#: The ``out_of_scope`` stamp of a row the last resort relaxed (04x-2).
RELAXED_OUT_OF_SCOPE = "relaxed_by_04t1"
#: The ``out_of_scope`` stamp of a row a YIELDING FAMILY holds above its cap
#: (RULINGS 2026-09-08d (2); sidecar ``yielded_rows``): read as lawful
#: yield under this heading, a VIOLATION under the law-true reading.
YIELDED_OUT_OF_SCOPE = "yielded_by_08d"
#: The ``out_of_scope`` stamp of a taxi-family CHORD row on a patch built
#: under the route law (RULINGS 2026-09-05aa/ab/ac) — stamped by
#: ``harness/census.py::stamp_withdrawn_taxi_chords`` from the sidecar's
#: ``taxi_route_pairs`` key, never inside ``run_checks``.
WITHDRAWN_TAXI_CHORD_OUT_OF_SCOPE = "withdrawn_law_05aa"
#: §39 (2): the ``out_of_scope`` stamp of a ``hairline_pair`` row whose
#: gap is ABOVE the degenerate floor (:data:`HAIRLINE_DEGENERATE_M`).
#: Measured and named, never counted for acceptance.
HAIRLINE_ABOVE_FLOOR_OUT_OF_SCOPE = "above_degenerate_floor"
#: §39 (2): the stamp of a row whose vertex stands ON the foreign edge
#: within the 11-dp identity quantum (:data:`HAIRLINE_ON_EDGE_M`).
HAIRLINE_ON_EDGE_OUT_OF_SCOPE = "on_the_edge"
OUT_OF_SCOPE_CLASSES: Dict[str, str] = {
    GROUNDSIDE_CUTBACK_OUT_OF_SCOPE:
        "THE CUT-BACK STRIP'S INTENT IS OPEN (issue #97 M1; Q-97 on #58): "
        "the terrace across the stand-off a zone band is cut back from a "
        "groundside road by.  No law governs what that strip carries yet, "
        "so the family names each step and never adjudicates it",
    SEA_WALL_OUT_OF_SCOPE:
        "THE WALL IS THE LAW (spec 37 (11) (2)/(3)/(5), owner RULINGS "
        "2026-09-15f item 2): the row NAMES a sea wall — an emitted edge "
        "standing on the declared shore, with its drop to the water, its "
        "level and its length.  A vertical drop from the quay to the "
        "water is what the owner asked for, so the family reports it and "
        "never adjudicates it",
    DECK_GROUND_TEAR_OUT_OF_SCOPE:
        "THE DECK'S GROUND IS THE CUT (#2072, spec 2072-kiah-deck-trench "
        "census row): one way of this adjacent-ground row is a hard deck's "
        "own ground -- the bank from the deck down to the trench floor or "
        "the band at the deck's edge, under the deck object.  Counted in its "
        "family, reported here, never adjudicated",
    SEA_WALL_TEAR_OUT_OF_SCOPE:
        "THE TEAR IS THE WALL (spec 37 (11) (5)): both vertices of this "
        "adjacent-ground row stand ON the declared shore, so the step it "
        "prices is the sea wall the law states, not a graded-band "
        "defect.  Counted in its family, reported here, never adjudicated",
    HAIRLINE_ON_EDGE_OUT_OF_SCOPE:
        "ON the foreign edge, not beside it (spec 39 (1)/(2)): the "
        "emitted vertex is within the 11-dp identity quantum of the "
        "edge, i.e. it IS a point of it as far as the identity join "
        "and the mesh's own 9-decimal .node grid can tell.  The "
        "mesher splits the foreign segment there and no wedge exists.  "
        "The shore weld's PROJECTION branch produces exactly these "
        "(KCLT round 2: three at 0.2-0.4 um).  It hides none of the "
        "four measured sites - the nearest, VMMC, is 0.0124 mm.",
    HAIRLINE_ABOVE_FLOOR_OUT_OF_SCOPE:
        "ordinary layout, not a hairline (spec 39 (2), owner RULINGS "
        "2026-09-13bk/13bt/13bu): the emitted vertex stands beside a "
        "foreign constrained edge, or the emitted segment is shorter "
        "than the identity spacing, but by MORE than the degenerate "
        "floor (10 mm).  The defect the law names is what the MESHER "
        "cannot build, and the four measured sites all sit far below "
        "the floor - LEMD 0.0594-0.2644 mm, VMMC 0.0124-0.0497 mm, "
        "KCLT 0.2401 and 2.7913 mm, SPLP 23.7 mm against the outer "
        "boundary (where -Y forbids relief at any gap, so THAT clause "
        "stands whatever the gap and lives in the mesh pre-flight).  A "
        "decimetre gap between two neighbouring rings is the layout: "
        "the CLEAN control CYXY reads 264 such rows and 0 under the "
        "floor.  Reported here so the population stays visible.",

    WITHDRAWN_TAXI_CHORD_OUT_OF_SCOPE:
        "withdrawn law (05aa): the row prices a TAXI-FAMILY pair by its "
        "CHORD (cap x straight distance), the reading the owner WITHDREW "
        "for the taxi family — RULINGS 2026-09-05aa (the route graph "
        "follows every curve of the taxi routes, never a chord across open "
        "pavement), 05ab (a taxi within-shape pair is priced over the "
        "CENTRELINE ROUTE between its attachment stations, never the "
        "chord) and 05ac (the law is expressed by the chain; the v2 verify's "
        "pair-over-route reading is the taxi family's instrument, and the "
        "oracle's taxi chord rows are reported apart as withdrawn law).  "
        "Stamped only on a patch whose sidecar carries ``taxi_route_pairs`` "
        "(a v2 patch under that law) and only on a chord at least "
        "``emit.within_shape.withdrawn_chord_min_m`` long (RULINGS "
        "2026-09-06p (3): a short stub|stub step is priced); a v1 patch is "
        "untouched.  A chord on a taxi-family RING with another face at an "
        "end (a taxiway vertex welded to a runway) is stamped only where its "
        "published route holds it (RULINGS 2026-10-28f: a taxiway's slope is "
        "judged along its route, never straight across the paved shape).  "
        "Counted in its family, reported under this heading, never "
        "adjudicated",
    "role_less_host_duplicate":
        "every way of the row is ROLE-LESS ARTICULATION geometry (an "
        "o4_feature way with no role tag) whose HOST shape's vertex set "
        "COVERS it.  Lead ruling " + ROLE_LESS_HOST_RULING + ": such a way "
        "is articulation, not a surface — \"where their geometry duplicates "
        "a host way's, rows belong to the HOST ONLY: one geometry, one row "
        "set\".  The host's own rows are that row set; this one is the "
        "duplicate.  REPORTED under its own heading and never dropped, the "
        "same treatment the version-deferred family gets",
    _CROWN_OUT_OF_SCOPE:
        "the crown-shortfall row sits at a RUNWAY OR TAXIWAY "
        "INTERSECTION, where the transverse MINIMUM is expressly not "
        "required: ICAO Annex 14 §3.1.19 — the runway transverse "
        "\"should not exceed 1.5 per cent or 2 per cent, as applicable, "
        "nor be less than 1 per cent EXCEPT AT RUNWAY OR TAXIWAY "
        "INTERSECTIONS\" (FAA Table 3-6 S-1 carries the same exception).  "
        "``runway_crossing`` IS that surface in this engine, and a node "
        "welded to one is on its boundary.  MEASURED and counted in the "
        "family like every other out-of-scope class; only the acceptance "
        "verdict skips it",
    RELAXED_OUT_OF_SCOPE:
        "the pair is a row THE LAST RESORT relaxed (RULINGS 2026-09-04t(1): "
        "where the hard set is infeasible at a site, the junior rows an IIS "
        "names take the least-total-variance slack) and it holds at its "
        "RELAXED cap — a chord at cap + excess, a pad on its solved plane, "
        "a frontage within its metre slack (spawner ruling 04x-2, "
        "2026-09-04: \"a row relaxed under 04t(1) is LAWFUL last resort: "
        "the oracle prices its relaxed cap and reports it under the "
        "heading, never as a violation — an airport with only relaxed "
        "rows is at zero\").  The population is the SOLVE's own sidecar "
        "``relaxed_rows`` publication, joined by the emitted node "
        "identities; a relaxed row over even its relaxed cap stays a "
        "violation.  Counted in its family, reported under this heading",
    YIELDED_OUT_OF_SCOPE:
        "the pair is a row of a YIELDING FAMILY (owner RULINGS 2026-09-08d "
        "(2), v1's priority model in v2: junction mesh, short-pair box, "
        "no-step route pairs, apron chords / edge portions, road profiles "
        "are PREFERENCES with an escalation ceiling, junior to the runway "
        "chord fit — they yield where the runway demands, as v1's per-edge "
        "caps did) and it holds at its BUILT grade published in the sidecar "
        "``yielded_rows`` (``cap_after``), joined by the emitted node "
        "identities.  The law-true reading (v1's) counts the same row as a "
        "violation at its cap: the census reports BOTH — counted in its "
        "family, reported under this heading, never adjudicated",
    "disconnected_ring":
        "the row lies wholly inside a groundside ring the ONE route graph "
        "does not reach — no route, frontage or weld coupling to the "
        "solved network.  Owner RULINGS 2026-08-06 (\"ONE graph\"): such "
        "geometry is NOT SOLVED, stays at its DEM seed by construction "
        "and mints nothing.  The rings come from the SOLVE's own answer "
        "(the disconnected_rings sidecar key), never a second predicate",
}


def row_adjudicated(family_key: str, row) -> bool:
    """Is this row part of the ADJUDICATED population?

    THE predicate ``adjudication`` splits on, factored out so a second
    reader (the site census's materiality accumulation, which may only be
    funded by real defects) tests the same thing rather than re-deriving
    "not deferred and not out of scope" — the census-wrapper defect at
    row granularity."""
    if family_key in VERSION_DEFERRED_FAMILIES:
        return False
    return not getattr(row, "out_of_scope", None)


def adjudication(rows_by_family_key) -> dict:
    """THE deferred-adjudication split for one census.

    ``rows_by_family_key`` is any iterable of ``(family_key, row)`` pairs
    (what ``harness/census.py`` already builds).  Returns

        {"ruling", "deferred_families", "deferred_total",
         "adjudicated_total", "adjudicated_by_side", "pass", "note"}

    where ``pass`` is the LAW's verdict — zero ADJUDICATED rows — and the
    deferred rows are carried alongside under their own heading rather
    than folded into either number.  One implementation, so the census,
    the oracle and any report quoting an "ADJ" number cannot drift (the
    battery computed exactly this by hand).
    """
    from collections import Counter as _Counter
    deferred = _Counter()
    out_of_scope = _Counter()
    adjudicated = []
    for key, row in rows_by_family_key:
        # The split predicate is ``row_adjudicated``; the two branches below
        # only name WHICH heading a non-adjudicated row is reported under.
        if key in VERSION_DEFERRED_FAMILIES:
            deferred[key] += 1
        elif getattr(row, "out_of_scope", None):
            # OUT OF SCOPE BY LAW, not by instrument choice.  The only
            # member today is ``disconnected_ring`` (RULINGS 2026-08-06,
            # "ONE graph"): geometry the route graph does not reach is
            # NOT SOLVED, so a grade row on it is not a violation of a
            # law that never governed it.  The rows are still measured
            # and still counted in their family — this is the same
            # report-but-do-not-adjudicate treatment the version-
            # deferred family gets, with its own heading.
            out_of_scope[row.out_of_scope] += 1
        else:
            adjudicated.append(row)
    sides = _Counter(row_side(r) for r in adjudicated)
    return {
        "ruling": DEFERRED_ADJUDICATION_RULING,
        "deferred_families": {k: {"n": deferred.get(k, 0), "why": why}
                              for k, why in
                              sorted(VERSION_DEFERRED_FAMILIES.items())},
        "deferred_total": int(sum(deferred.values())),
        "out_of_scope_classes": {k: {"n": v, "why": OUT_OF_SCOPE_CLASSES.get(
            k, "unnamed out-of-scope class")}
            for k, v in sorted(out_of_scope.items())},
        "out_of_scope_total": int(sum(out_of_scope.values())),
        "adjudicated_total": len(adjudicated),
        "adjudicated_by_side": {
            "airside": sides.get("airside", 0),
            "groundside": sides.get("groundside", 0),
            "mixed": sides.get("mixed", 0),
            "unknown": sides.get("unknown", 0),
        },
        "pass": not adjudicated,
        "note": (f"adjudicated = every law-true row EXCLUDING the "
                 f"version-deferred classes (RULINGS "
                 f"{DEFERRED_ADJUDICATION_RULING}) and the out-of-scope "
                 f"classes (RULINGS {OUT_OF_SCOPE_RULING}); both are "
                 f"REPORTED under their own headings and never dropped"),
    }


# ══════════════════════════════════════════════════════════════════════
# THE MATERIALITY FLOOR (owner ruling RULINGS 2026-08-07)
# ══════════════════════════════════════════════════════════════════════
#
# THE OWNER'S WORDS: "when I was building osm patch files by hand I never
# set an elevation in increments smaller than 1 meter… we don't want any
# sharp bumps, but we don't need to be grading to less than 0.5m."
#
# The interview ruled it ADJUDICATION-ONLY first: the law and the solver
# are untouched, the census keeps MEASURING every row, and a defect SITE is
# ACTIONABLE only if its unlawful excess ACCUMULATES to the floor.  Value
# quantization of the OUTPUT was REJECTED in the same ruling (the
# dense-node staircase trap — the hand files were smooth at 1 m increments
# because they were SPARSE), which is why nothing here rounds a value.
#
# Three parts, three knobs, each carrying its clause:
#
#   (1) THE FLOOR       a site under 0.5 m of accumulated unlawful excess
#                       is not actionable.
#   (2) THE SHARP GUARD …unless one of its rows is a single step >= 0.15 m
#                       or sits at >= 2x its own cap.  "We don't want any
#                       sharp bumps" is the half of the sentence a bare
#                       accumulation floor would throw away: 40 rows of
#                       1 cm and one 20 cm cliff accumulate the same.
#   (3) RUNWAY EXEMPT   a site touching the runway family is ALWAYS
#                       actionable — reg-derived precision governs there
#                       (CIFP threshold values, RUNWAY_END_GRADE, the FAA
#                       vertical-curve K-factors), and "0.5 m is close
#                       enough" is not a statement anyone made about a
#                       runway profile.
#
# The floor is PROVISIONAL (the owner said so), which is why sub-floor
# sites are REPORTED under their own label rather than dropped — the
# counted-never-dropped convention this repo already runs on
# (VERSION_DEFERRED_FAMILIES, OUT_OF_SCOPE_CLASSES).  Moving the constant
# must change a number in a report, never make evidence disappear.
MATERIALITY_FLOOR_RULING = (
    "2026-08-07 (owner) — Materiality floor: 0.5 m accumulated, guarded, "
    "runways exempt")

#: (1) THE FLOOR, metres of ACCUMULATED unlawful excess per SITE.
MATERIALITY_FLOOR_M = 0.5

#: (2a) THE SHARP GUARD, single-step half: metres.  A step this tall is a
#: bump the owner named ("we don't want any sharp bumps") regardless of how
#: little the site accumulates.
MATERIALITY_SHARP_STEP_M = 0.15

#: (2b) THE SHARP GUARD, steepness half: a MULTIPLE of the row's own cap.
#: Expressed as a multiple rather than an absolute grade because the caps
#: this battery spans differ by more than 5x (1 % apron … 8 % service
#: road), and "twice the law" means the same thing on all of them.
MATERIALITY_SHARP_GRADE_CAP_MULTIPLE = 2.0

#: (3) THE RUNWAY FAMILY.  The repo's own definition, in two places that
#: already agree: ``tools/flex_audit.RUNWAY_ROLES`` and the "# runway
#: family" head of ``layout.AUTHORITY_PRECEDENCE`` (ROLE_RUNWAY,
#: ROLE_RUNWAY_CROSSING — the runway surface and the runway-interpolated
#: crossings, which ``_ROUTE_BAND_SKIP_ROLES`` calls "the anchors
#: themselves").  NOTE (blast role-literal hazard): renaming a ROLE_* VALUE
#: in auto_patch/layout.py silently empties this set.
MATERIALITY_RUNWAY_FAMILY_ROLES: FrozenSet[str] = frozenset({
    "runway", "runway_crossing",
})

#: §40 (5) (4) THE ``runway_step`` MATERIALITY FLOOR — the v2 law's own
#: ``emit.materiality.runway_step_m`` where the v2 tables are importable,
#: with the literal fallback the no-engine census keeps (the twin asserts
#: the two are the same number).
try:                                                   # pragma: no cover
    from auto_patch_v2.law import Law as _RW_STEP_LAW_CLS
    _RUNWAY_STEP_M = float(
        _RW_STEP_LAW_CLS.for_airport("ZZZZ").tables.emit.materiality.runway_step_m)
except Exception:                                      # pragma: no cover
    _RUNWAY_STEP_M = 0.10

#: THE SUB-FLOOR LABEL — the counted-never-dropped register for sites the
#: floor takes out of the actionable count.  Same shape as
#: ``VERSION_DEFERRED_FAMILIES`` / ``OUT_OF_SCOPE_CLASSES``: label -> why,
#: read by the census's site section, twin-asserted in tests/test_harness.py.
MATERIALITY_SUB_FLOOR_LABEL = "sub_floor"
MATERIALITY_SUB_FLOOR_CLASSES: Dict[str, str] = {
    MATERIALITY_SUB_FLOOR_LABEL:
        "the site's ADJUDICATED rows accumulate less than the "
        "materiality floor of unlawful excess AND no row trips the sharp "
        "guard AND no runway-family role is present — owner RULINGS "
        "2026-08-07 (\"we don't need to be grading to less than 0.5m\").  "
        "The site is still measured, still carries every row, and is "
        "reported under this label in every site table; the floor is "
        "PROVISIONAL and moving it must change a number here, never make "
        "a site disappear",
}

#: FAMILIES A METRES FLOOR CANNOT MEASURE.  ``lateral_contiguity`` prices a
#: CAP, not a surface: its ``de_m`` is ``eff - law_cap``, a bare decimal
#: GRADE difference, and the law priced no span at all (``distance_m == 0``,
#: ``elev_a == elev_b == 0``).  Summing that number into a metre
#: accumulation is the two-instruments failure inside one headline — 0.03
#: would read as 3 cm of grading owed when it is a 3-percentage-point cap
#: breach.  A FLOOR MAY ONLY RELAX WHAT IT CAN MEASURE, so a site carrying
#: one of these rows stays ACTIONABLE and says why.  (Measured on the frame
#: of record: this is the ONLY family emitting zero-span rows — 17 of
#: 30,548 — every other zero-span row shape the code can construct is a
#: genuine step in metres.)
MATERIALITY_UNMEASURED_FAMILIES: Dict[str, str] = {
    "lateral_contiguity":
        "the row prices a CAP, not metres — de_m is a grade difference "
        "(eff - law_cap) and the law priced no span — so a metres floor "
        "has nothing to compare.  The site stays ACTIONABLE: a floor may "
        "only relax what it can measure",
}

#: THE ACCUMULATION RULE, in one sentence, quoted verbatim into every site
#: report so an actionable count is never read without the summation that
#: produced it (the ``SITE_RULE`` convention one level up).
MATERIALITY_ACCUMULATION_RULE = (
    "a site's ACCUMULATION is the sum of row_excess_m over its ADJUDICATED "
    "rows only (a version-deferred or out-of-scope row is not a defect and "
    "may not fund a defect's materiality).  row_excess_m is derived from "
    "the fields the row already carries, never re-measured: for a STEP row "
    "the step height; for a graded pair the metres its elevation "
    "difference exceeds its own cap over its own span "
    "(excess_pct/100 x distance_m), floored at 0 and capped at |de| "
    "because a row can never be more unlawful than its whole elevation "
    "difference; and for a row the law priced as a PURE VERTICAL quantity "
    "(distance_m == 0, or a cap-0 law that reports grade_pct == 0 such as "
    "the drainage-spine dam) the magnitude itself.  A row from an "
    "UNMEASURED family (MATERIALITY_UNMEASURED_FAMILIES: the "
    "cap-not-metres shapes) contributes 0 and makes its site actionable "
    "outright")


def row_cap_pct(row) -> Optional[float]:
    """The row's OWN cap, in percent — ``grade_pct - excess_pct``.

    The cap is not a field on ``Violation``; it is the difference of two
    fields every graded row carries, which is why this is an accessor and
    not a second cap resolver (``_role_grade_limit`` is the only one, and
    it needs the way's tags, the sidecar's baked caps and the fan-ramp
    zones — none of which a row carries).  ``None`` when the row carries no
    grade semantic at all (a step row)."""
    grade = getattr(row, "grade_pct", None)
    excess = getattr(row, "excess_pct", None)
    if grade is None or excess is None:
        return None
    return float(grade) - float(excess)


def row_step_m(row) -> Optional[float]:
    """The row's SINGLE STEP height in metres, or ``None`` if the row is a
    graded pair rather than a vertical discontinuity.

    Two shapes carry one: an ``EdgeStep`` (``step_m``), and a ``Violation``
    the law priced over ZERO run — the terrace ACTUAL-step and the
    lateral-contiguity rows, whose ``distance_m`` is 0 by construction
    because there is no span to divide by."""
    step = getattr(row, "step_m", None)
    if step is not None:
        return abs(float(step))
    dist = getattr(row, "distance_m", None)
    de = getattr(row, "de_m", None)
    if de is not None and (dist is None or float(dist) == 0.0):
        return abs(float(de))
    return None


def row_excess_m(row, family_key: Optional[str] = None) -> float:
    """The row's UNLAWFUL EXCESS in metres — see
    ``MATERIALITY_ACCUMULATION_RULE``, which states this function in one
    sentence and is printed with every count it produces.

    NOT ``row_magnitude``: a 3.2 m rise over 200 m of taxiway at a 1.5 %
    cap is a 3.2 m MAGNITUDE and a 0.2 m EXCESS, and it is the second
    number the owner's floor is about ("we don't need to be grading to less
    than 0.5m" is a statement about how much grading is owed, not about how
    much relief exists).

    ``family_key`` is the row's law family when the caller has it (the site
    census always does).  It is the ONE thing this function cannot read off
    the row, and it is what keeps a cap-not-metres family
    (``MATERIALITY_UNMEASURED_FAMILIES``) out of a metre sum.
    """
    if family_key is not None and family_key in MATERIALITY_UNMEASURED_FAMILIES:
        return 0.0
    step = getattr(row, "step_m", None)
    if step is not None:
        return abs(float(step))
    de = abs(float(getattr(row, "de_m", 0.0) or 0.0))
    grade = getattr(row, "grade_pct", None)
    excess = getattr(row, "excess_pct", None)
    dist = getattr(row, "distance_m", None)
    if grade is None or excess is None or not grade:
        # No grade semantic (a cap-0 law: the drainage-spine dam reports
        # grade 0 / excess 0 and puts the whole shortfall in ``de_m``), or
        # a row with no grade fields at all.
        return de
    if dist is None or float(dist) <= 0.0:
        # Priced over zero run — the magnitude IS the excess.
        return de
    return max(0.0, min(de, float(excess) / 100.0 * float(dist)))


def row_is_sharp(row) -> Optional[str]:
    """The NAME of the sharp-guard clause this row trips, else ``None``.

    ``"step"`` — a single step at or over ``MATERIALITY_SHARP_STEP_M``.
    ``"grade"`` — a local grade at or over
    ``MATERIALITY_SHARP_GRADE_CAP_MULTIPLE`` x its own cap; a row whose cap
    is ZERO OR NEGATIVE (a cap-0 law, or the near-miss frontage sentinel)
    trips on ANY positive grade, because a law that allows no grade at all
    is exceeded by any of it.  Returns the clause name rather than a bool so
    a report can say WHICH half fired without a second lookup.
    """
    step = row_step_m(row)
    if step is not None and step >= MATERIALITY_SHARP_STEP_M:
        return "step"
    cap = row_cap_pct(row)
    grade = getattr(row, "grade_pct", None)
    if cap is None or grade is None:
        return None
    grade = float(grade)
    if cap > 0.0:
        if grade >= MATERIALITY_SHARP_GRADE_CAP_MULTIPLE * cap:
            return "grade"
    elif grade > 0.0:
        return "grade"
    return None


def row_runway_family(row) -> bool:
    """True when either of the row's ways is a RUNWAY-FAMILY surface —
    read through ``effective_role`` so a role-less articulation way sided
    with a runway host is exempt with it."""
    a = getattr(row, "way_a", None) or getattr(row, "way_v", None)
    b = getattr(row, "way_b", None) or getattr(row, "way_e", None)
    for w in (a, b):
        if w is None:
            continue
        if effective_role(w) in MATERIALITY_RUNWAY_FAMILY_ROLES:
            return True
    return False


from check_grade_lib.context import (  # noqa: E402,F401,I001
    DESIGN_TARGET_HEADING,
    DESIGN_TARGET_RULING,
    design_target_summary,
    law_context_from_sidecar,
    sidecar_evidence,
    SIDECAR_EVIDENCE_KEYS,
    SIDECAR_LAW_KEYS,
    USER_EDITED_LABEL,
    user_edited_label,
    UserEditedPatchUnjudged,
)


#: THE LAW-TRUE NUMERIC FRAME.  The knobs ``run_checks_law_true`` binds —
#: named here rather than written as call literals so a report can SERIALISE
#: the frame its numbers were taken in (RULINGS 2026-08-06 "Instrument truth
#: is law", binding point 3: every reported number carries its frame).  Two
#: census JSONs are comparable only if these agree; before they were in the
#: report they were knowable only by reading this function's source at the
#: tree the census ran from.  Values unchanged from the call literals they
#: replace.
LAW_TRUE_KNOBS: Dict[str, float] = {
    "max_grade_pct": 1.5,
    "proximity_m": SHARED_VERTEX_TOL_M,   # the solver's weld tolerance
    "edge_search_m": 5.0,
    "edge_step_m": 0.5,
}


def run_checks_law_true(osm_path, *, family_out: Optional[dict] = None,
                        quiet: bool = True, top_n: int = 0,
                        announce: bool = False, **overrides):
    """``run_checks`` in the patch's OWN law frame — the law-true census.

    Reads every law keyword from the sidecar (``law_context_from_sidecar``)
    and applies the same numeric knobs the suite uses (``LAW_TRUE_KNOBS``:
    proximity = the solver's weld tolerance, 5 m edge search, 0.5 m step).
    This is THE entry point: the CLI, ``tools/harness/census.py`` and any
    test that wants a law-true count must call it rather than assembling
    kwargs.
    """
    ctx = law_context_from_sidecar(osm_path, announce=announce)
    ctx.update(overrides)
    return run_checks(
        Path(osm_path), top_n=top_n, quiet=quiet,
        family_out=family_out, **LAW_TRUE_KNOBS, **ctx)


#: a way's OWN census side, from the sidecar ``face_sides`` by
#: ``shapeID`` (#1777) — set only where the face's side is not its role's
FACE_SIDE_TAG = "o4_face_side"


def tag_face_sides(ways, face_sides: Optional[dict]) -> None:
    """Tag every way whose ``shapeID`` the sidecar ``face_sides`` names
    with its face's side (:data:`FACE_SIDE_TAG`), which :func:`row_side`
    reads before the role.  A REPORT partition only: the law's own gate
    (``_is_groundside``) stays on the role, so no row appears or goes."""
    if not face_sides:
        return
    for w in ways:
        side = face_sides.get(str(w.tags.get("shapeID")))
        if side:
            w.tags[FACE_SIDE_TAG] = side


def row_side(row) -> str:
    """AIRSIDE / GROUNDSIDE / MIXED for one violation or step row.

    Uses THIS module's ``_is_groundside`` — the law's own partition, the one
    that decides whether a designed retaining wall exempts a step.  It is
    NOT ``auto_patch.geom_guard._AIRSIDE_ROLES``, which is a different
    partition built for the geometry guard and disagrees on
    ``service_junction`` and ``building``; censuses that used it were
    measuring a different population than the law was.

    MIXED is reported separately rather than folded into AIRSIDE.  Owner
    law ("airside is king") means a mixed row counts AGAINST airside for
    acceptance — the split is reported so the reader can see the pull, not
    so it can be discounted.

    ROLE-LESS ARTICULATION WAYS SIDE WITH THEIR HOST (lead ruling
    2026-08-07): the side is read through ``effective_role``, so a way with
    no role of its own is never reported as airside-by-default.  The LAW's
    own partition (``_is_groundside``, which GATES the cross-boundary step
    checks) is deliberately untouched: re-siding a report is adjudication,
    re-siding the law's gate would change which rows exist.
    """
    def _gs(w):
        side = (getattr(w, "tags", None) or {}).get(FACE_SIDE_TAG)
        return side == "groundside" if side else effective_role(w) in _GROUNDSIDE_ROLES
    a = getattr(row, "way_a", None) or getattr(row, "way_v", None)
    b = getattr(row, "way_b", None) or getattr(row, "way_e", None)
    if a is None:
        return "unknown"
    if b is None:
        return "groundside" if _gs(a) else "airside"
    ga, gb = _gs(a), _gs(b)
    if ga and gb:
        return "groundside"
    if ga or gb:
        return "mixed"
    return "airside"


#: THE ROW SHAPES ``run_checks`` emits, as ordered ``(first, second)``
#: attribute-name pairs: a grade violation carries ``pt_a``/``pt_b``, an
#: edge step the vertex and its projection.  THE REGISTER, not a comment:
#: :func:`row_points` reads it, and ``tests/test_harness.py`` drives its
#: "no second endpoint accessor" greps off it — so a NEW row shape is
#: added HERE, once, and every reader and every twin extends with it.
#: Order is PRECEDENCE: the first pair whose first key is set wins.
ROW_POINT_KEYS: Tuple[Tuple[str, str], ...] = (("pt_a", "pt_b"),
                                               ("vert_pt", "proj_pt"))


def row_points(row):
    """THE ROW'S TWO ENDPOINTS in the census's own metre frame, as
    ``(a, b)`` — ONE spelling for every row shape in
    :data:`ROW_POINT_KEYS`.

    This is the ``site_m`` of the row dump (``harness/census.row_record``)
    and the point pair every site printer projects back to lat/lon
    (``_stamp_row_sites``).  It is THE only implementation in the tree
    (issue #191): ``tools/harness/census.py`` used to carry an independent
    copy for its ``--sites`` clustering, and a bare ``pt_a``/``pt_b`` read
    in its ``--zone-split``; both now read this.  A second copy is the
    census-wrapper defect — two readers of one row shape look identical
    until a late-added key (``vert_pt``/``proj_pt`` was exactly that)
    reaches only one of them.

    A row of no registered shape reads ``(None, None)`` rather than
    raising: callers treat a missing site as "unknown", never as an error.
    """
    for first, second in ROW_POINT_KEYS:
        a = getattr(row, first, None)
        if a is not None:
            return a, getattr(row, second, None)
    return None, None


def row_roles(row) -> Tuple[str, str]:
    """The (role_a, role_b) pair of a row, '?' where a way is absent.

    Read through ``effective_role``: a ROLE-LESS feature way reports its
    HOST's role (lead ruling 2026-08-07), so ``?|?`` in a class table means
    "no host could be resolved", not "the emitter shipped a bare way".

    THE FACES ON EACH SIDE, NOT THE RING THE PAIR WAS WALKED ON (owner
    RULINGS 2026-09-12aj (c)).  A within-shape pair is walked on ONE ring,
    so both its ways are that ring: LEMD's 81 % rise — the T4S pad rim
    standing 1.22 m over the apron 1.5 m away, in front of the noses of
    stands 336/338/334/340 — read ``building|building`` and the cockpit
    block's rolled-on test therefore said "landside, visual only".  The
    vertex is SHARED by apron ``pav12`` and pad ``building12``, and the
    law's own answer to who owns a shared value is the SENIOR face
    (``precedence.toml`` authority order).  ``run_checks`` stamps that
    answer per endpoint (``role_a`` / ``role_b``) and this prefers it;
    a row no vertex index could place keeps the way-based reading.
    """
    def _r(w):
        return effective_role(w) or "?"
    a = getattr(row, "way_a", None) or getattr(row, "way_v", None)
    b = getattr(row, "way_b", None) or getattr(row, "way_e", None)
    return (getattr(row, "role_a", None) or _r(a),
            getattr(row, "role_b", None) or _r(b))


def row_magnitude(row) -> float:
    """The row's own severity in metres: |de| for a grade violation, the
    step height for an edge step.  One accessor so worst-row tables from
    different lanes are the same number."""
    for attr in ("de_m", "step_m"):
        v = getattr(row, attr, None)
        if v is not None:
            return abs(float(v))
    return 0.0


# ══════════════════════════════════════════════════════════════════════
# THE COCKPIT BLOCK — the reading rule for every bar
# (owner RULINGS 2026-09-12x/12y; design-surface-spec §31 (6),
#  object-placement-spec §17)
# ══════════════════════════════════════════════════════════════════════
# Owner: "our goal is to increase the realism of a simulated airports
# terrain so that it looks believable to a pilot viewing the world from
# inside an airplane cockpit, so sharp, unnatural cuts, or rises, things
# that would effect the airplanes motion are critical, but centimeter
# accuracy or anything invisible to the pilot is not important."
#
# THIS IS A CLASSIFICATION, NOT A MEASUREMENT.  No row is created, moved,
# dropped or re-priced here: ``run_checks`` produces exactly the rows it
# always produced, and every one of them lands in exactly ONE of three
# buckets.  The block therefore cannot change a census number — it says
# which of the census's own numbers the pilot feels, which he sees, and
# which are report.  ``cockpit_block`` asserts the partition in
# production, the same way the site clustering does.
#
# ONE CODE PATH: ``tools/harness/census.py``, this module's CLI and the
# pytest fixtures all call ``cockpit_block`` / ``cockpit_block_lines``.
# The three numbers come from the law tables (``emit.toml [cockpit]``,
# read through ``auto_patch_v2.law.tables.cockpit``) and the ROLLED-ON
# role set from ``precedence.toml`` (``tables.rolled_on_roles``) — never a
# literal list here: that is the census-wrapper defect applied to a
# reading rule.

#: The three buckets, in the order the block prints them.
COCKPIT_MOTION = "critical_motion"
COCKPIT_VISUAL = "critical_visual"
COCKPIT_REPORT = "report"
COCKPIT_BUCKETS: Tuple[str, ...] = (COCKPIT_MOTION, COCKPIT_VISUAL,
                                    COCKPIT_REPORT)

#: The owner rulings this block reads under, quoted in its heading.  12ad
#: is round 2's SPAN RULE (a step-family row read over more than the law's
#: weld spacing is a SLOPE, judged by its cap, and is REPORT) and 12af is
#: round 3's CLIFF ESCAPE, which bounds it; 12aj is round 4, which repaired
#: the three READER defects the block's own output exposed (a rate row with
#: no coordinate, a rate row's half span, and the cliff escape unable to
#: reach a grade-class family or to see the faces on each side of a pair).
COCKPIT_RULING = "2026-09-12x/12y/12ad/12af/12aj"

_COCKPIT_LAW_CACHE: Optional[dict] = None


def cockpit_law(*, refresh: bool = False) -> dict:
    """THE COCKPIT FRAME's own numbers, from the law tables.

    ``{motion_step_m, visual_m, approach_km, approach_m,
    approach_half_width_m, cliff_grade,
    weld_tol_m, rolled_on, runway_family, family_class}`` — the three ``emit.toml [cockpit]`` keys, the ROLLED-ON
    role set derived from ``precedence.toml``, and every law family's
    declared cockpit class from ``families.toml``.

    Raises when a registered ``LAW_FAMILIES`` key has no family table: an
    unclassed family would silently fall into REPORT, which is exactly the
    "a census dropped a family" failure this repo keeps paying for.
    """
    global _COCKPIT_LAW_CACHE
    if _COCKPIT_LAW_CACHE is not None and not refresh:
        return _COCKPIT_LAW_CACHE
    from auto_patch_v2.law import tables as _T
    law = _T.load_default()
    ck = _T.cockpit(law)
    fam_class = {k: f.cockpit for k, f in law.tables.families.items()}
    missing = [k for k, _t, _b in LAW_FAMILIES if k not in fam_class]
    if missing:
        raise RuntimeError(
            f"cockpit: law family(ies) {missing} are registered in "
            f"check_grade.LAW_FAMILIES but carry no families.toml entry, so "
            f"their rows would have no cockpit class — add the family (with "
            f"its `cockpit` key) to law/families.toml")
    _COCKPIT_LAW_CACHE = {
        "motion_step_m": float(ck.motion_step_m),
        "visual_m": float(ck.visual_m),
        "approach_km": float(ck.approach_km),
        "approach_m": float(ck.approach_km) * 1000.0,
        # §31 (2) as amended by owner RULINGS 2026-09-12al: the corridor's
        # lateral half-width.  With ``approach_m`` it IS the corridor —
        # built by ``auto_patch_v2.law.approach_corridor``, the SAME class
        # the engine's mouth gate reads (§29 (1)).
        "approach_half_width_m": float(ck.approach_half_width_m),
        # §29 (7) THE RUNWAY LATERAL BAND (Fable 2026-09-13; owner RULINGS
        # 2026-09-13bm (ii)): the corridor runs BEYOND each threshold and
        # never BESIDE the runway, so a defect 192 m abeam the runway at
        # mid-length read "beyond".  Built by the SAME
        # ``auto_patch_v2.law.approach_corridor`` module the corridor is.
        "runway_view_half_width_m": float(ck.runway_view_half_width_m),
        "rolled_on": frozenset(_T.rolled_on_roles(law)),
        # §31 (7) THE CLIFF (RULINGS 2026-09-12af), resolved from the design
        # surface's own bank slope — never a number typed here
        "cliff_grade": float(_T.cliff_grade(law)),
        # §31 (1) says "between WELDED NEIGHBOURS", and owner RULINGS
        # 2026-09-12ad made that clause a BUCKET RULE: a step-family row
        # whose two ends are farther apart than this is a SLOPE — grade,
        # judged by its cap — and is REPORT however large.  The number is
        # the census's own contact tolerance
        # (``emit.instrument.step_contact_tol_m``, the emit weld spacing:
        # "a vertex touches a foreign edge within this"), which is where
        # "welded neighbours" is already written down in the law.
        "weld_tol_m": float(law.tables.emit.instrument.step_contact_tol_m),
        "runway_family": frozenset(law.tables.precedence.runway_family.members),
        "family_class": fam_class,
    }
    return _COCKPIT_LAW_CACHE


def cockpit_geometry(ways: List["Way"], nodes: Dict[str, Tuple[float, float]],
                     ll_to_m, *, law: Optional[dict] = None) -> dict:
    """§31 (2)'s TWO RANGES, from the patch's own geometry — the airport
    BOUNDARY rings and the RUNWAY-family centre geometry, in the census's
    own metre frame.

    Both come out of the emitted patch that is already parsed; nothing is
    measured and no file is read.  ``boundary_rings`` are the rings of the
    ``boundary`` role (TAXI scale: inside one of them is inside the
    airport); ``runway_axes`` are the runway-family rings' PRINCIPAL AXES
    (``grade_law.runway_axis_and_width``, joined across the fragments a
    tile cut or a crossing leaves, by the runway's own ref — the law's own
    idea of where a runway's centreline is, never a second one), and
    ``corridor`` is the ``ApproachCorridor`` built from them: per runway
    END, ``approach_km`` beyond the threshold along the extended
    centreline, ``approach_half_width_m`` to each side (owner RULINGS
    2026-09-12al).  THE SAME CLASS the engine's mouth gate reads — the
    engine derives its axes from ``airport.runways`` (the apt.dat
    thresholds), the harness from the emitted rings, and
    ``tests/auto_patch_v2/test_v2approachcorridor.py`` pins the two
    against one fixture.

    A patch with NO boundary ring (the boundary role is not always
    emitted) falls back to the corridor alone, and a patch with no runway
    geometry to the boundary alone; both are STATED in the block rather
    than assumed away.
    """
    law = law or cockpit_law()
    runway_family = law["runway_family"]
    rings: List[List[Tuple[float, float]]] = []
    axis_pts: Dict[str, List[Tuple[float, float]]] = defaultdict(list)
    for w in ways:
        role = effective_role(w)
        if role is None:
            continue
        # OPEN vertex list: a closed ring repeats its first vertex and the
        # repeat weights one corner twice in the principal-axis fit (the
        # frame-congruence rule the strip reader already follows).
        nids = w.nids
        if len(nids) > 1 and nids[0] == nids[-1]:
            nids = nids[:-1]
        pts = [ll_to_m(*nodes[n]) for n in nids if n in nodes]
        if len(pts) < 2:
            continue
        if role == "boundary":
            rings.append(pts)
        if role in runway_family:
            # joined across the fragments a tile cut or a crossing leaves,
            # by the runway's own ref — a fragment's principal axis is not
            # the runway's
            axis_pts[w.ref or w.wid].extend(pts)
    axes: List[Tuple[Tuple[float, float], Tuple[float, float], str]] = []
    for ref, pts in sorted(axis_pts.items()):
        ax = (_runway_axis_and_width(pts)
              if _runway_axis_and_width is not None else None)
        if not ax:
            continue
        (ax0, ay0), (ax1, ay1) = ax[0], ax[1]
        if math.hypot(ax1 - ax0, ay1 - ay0) < 1.0:
            continue
        axes.append(((ax0, ay0), (ax1, ay1), str(ref)))
    corridor = _ApproachCorridor(axes, law["approach_m"],
                                 law["approach_half_width_m"])
    band = _RunwayViewBand(axes, law["runway_view_half_width_m"])
    return {"boundary_rings": rings,
            "runway_axes": axes,
            "corridor": corridor,
            "runway_band": band,
            "ll_to_m": ll_to_m}


def _cockpit_in_ring(rings, x: float, y: float) -> bool:
    """Ray-cast point-in-polygon over any of ``rings`` (metre frame)."""
    for ring in rings:
        inside = False
        n = len(ring)
        j = n - 1
        for i in range(n):
            xi, yi = ring[i]
            xj, yj = ring[j]
            if (yi > y) != (yj > y):
                dy = yj - yi
                if dy and x < xi + (y - yi) * (xj - xi) / dy:
                    inside = not inside
            j = i
        if inside:
            return True
    return False


def cockpit_in_view(geometry: Optional[dict], lat, lon) -> Tuple[bool, str]:
    """§31 (2): is this row where a pilot looks?  ``(in_view, why)``.

    ``taxi`` inside a boundary ring, ``approach`` inside THE APPROACH
    CORRIDOR — per runway end, ``approach_km`` beyond the threshold along
    the extended centreline, ``approach_half_width_m`` to each side
    (owner RULINGS 2026-09-12al) — ``beyond`` outside both, ``unlocated``
    for a row the census could not give a coordinate.  AN UNLOCATED ROW IS
    IN VIEW: a defect whose place we cannot name is never dismissed for
    being far away, and the block prints how many there were.

    THE RETIRED READING: "within ``approach_km`` of a runway axis", a 5 km
    disc around every runway vertex, which admitted the whole airport and
    5 km of country around it and discriminated nothing.  It is DELETED,
    not gated — the corridor is the only approach test, and the
    ``approach_m`` argument that carried the disc's radius is gone with
    it so no caller can pass a second reading in.
    """
    if lat is None or lon is None or not geometry:
        return True, "unlocated"
    x, y = geometry["ll_to_m"](float(lat), float(lon))
    if _cockpit_in_ring(geometry["boundary_rings"], x, y):
        return True, "taxi"
    corridor = geometry.get("corridor")
    if corridor is not None and corridor.holds(x, y):
        return True, "approach"
    # §29 (7) THE RUNWAY LATERAL BAND (owner RULINGS 2026-09-13bm (ii)):
    # what a pilot reads BESIDE the runway, which the corridor — beyond
    # the thresholds only — never covered.
    band = geometry.get("runway_band")
    if band is not None and band.holds(x, y):
        return True, "runway"
    return False, "beyond"


def cockpit_classify(family: str, row, *, law: dict,
                     geometry: Optional[dict] = None) -> Tuple[str, str]:
    """The bucket and the REASON for ONE census row — §31 (1)/(2)/(3).

    THE SPAN RULE FIRST (owner RULINGS 2026-09-12ad, round 2): a
    ``step``-class row whose two ends are farther apart than
    ``weld_tol_m`` is a SLOPE, not a discontinuity — "a height difference
    over 40-145 m of pavement" — and is GRADE, judged by its own cap, and
    belongs in REPORT.  §31 (1) says "between WELDED neighbours" and this
    is that clause applied: it is what separates a 2.7 m rise over 81 m of
    taxiway (a 3.3 % ramp, reported) from a 2.7 m step at a joint (the
    thing the aircraft hits).  Round 1 classed both as critical motion and
    LEMD read 452; the ruling reclassified them.

    * a ``step``-class family over ``motion_step_m`` BETWEEN WELDED
      NEIGHBOURS with BOTH sides rolled-on (runway family / taxi family /
      apron+stands) is CRITICAL MOTION: the aircraft feels it;
    * a ``grade_break``-class family (the arc / curve RATE laws) on
      rolled-on roles is CRITICAL MOTION by its own law's bound — the row
      exists only because the rate law was exceeded, so there is no second
      threshold and no span test to apply;
    * a WELDED ``step``-class row over ``visual_m`` that is IN VIEW is
      CRITICAL VISUAL — a sharp cut, rise, seam or tear the pilot sees;
    * §31 (7) THE CLIFF ESCAPE (owner RULINGS 2026-09-12af): a SPANNED row
      whose implied grade ``|dz| / span`` exceeds ``cliff_grade`` — the
      design surface's own 1:3 bank, the steepest slope it builds as
      natural ground — is a CUT or a RISE, not a slope, and is judged as
      though it were welded, under the reason ``cliff``.  LEMD's
      ``strip_seam_tear``, 8.27 m over 3.01 m, is the row that made the
      rule; on rolled-on pavement such a row is CRITICAL MOTION, because
      no aircraft rolls a 1:3;
    * everything else is REPORT: every SPANNED step-family reading, every
      ``grade``-class slope excess, every ``keepout`` presence row,
      everything under a threshold, and every visual row beyond the
      boundary and the approach corridor (§31 (3): landside grade laws are
      TARGETS, never gates).
    """
    cls = law["family_class"].get(family, "grade")
    # THE SENTINEL IS CRITICAL UNCONDITIONALLY (RULINGS 2026-09-13, lane
    # ``v2zerocrater``): a vertex tens of metres below the patch's own
    # ground band is not a height difference to be priced against a
    # threshold and not a question of view — it is a hole in the design
    # surface, and a hole is critical at any airport it touches.
    if cls == "sentinel":
        return COCKPIT_VISUAL, "sentinel"
    # THE HAIRLINE IS CRITICAL UNCONDITIONALLY (§39 (2), owner RULINGS
    # 2026-09-13bk): an edge laid beside a foreign constrained edge is a
    # LOAD-TIME and TEXTURE defect, not a height — there is no threshold
    # to price it against and no view test to pass.  The mesher fills the
    # wedge with a Steiner cascade wherever it is.
    if cls == "unmeshable":
        return COCKPIT_VISUAL, "unmeshable"
    # A DECLARED WALL TERRACE IS EXEMPT (owner RULINGS 2026-10-19l, #988: "the census
    # exempts declared wall terraces", as 19c exempts object-decked
    # trenches): the groundside cut-back is the step the build stands a band
    # off a road by on purpose — an in-band road below the band meets it at
    # a retaining wall (19i) — so the §31 (7) cliff escape never reaches it.
    if cls == "terrace":
        return COCKPIT_REPORT, "declared_terrace"
    mag = row_magnitude(row)
    roles = row_roles(row)
    rolled = law["rolled_on"]
    both_rolled = all(r in rolled for r in roles)
    over_motion = both_rolled and mag > law["motion_step_m"]
    over_visual = mag > law["visual_m"]
    span = float(getattr(row, "distance_m", 0.0) or 0.0)
    # §31 (7) as amended by owner RULINGS 2026-09-12aj (c): THE CLIFF
    # ESCAPE REACHES EVERY FAMILY.  It was written inside the ``step``
    # branch, so the two SHARPEST readings of LEMD's T4S wall — a
    # ``within_shape`` 81 % and a ``cross_shape`` 240 % — could not be
    # cliffs at all: those families are class ``grade``, and a grade class
    # meant REPORT however steep.  A cut is a cut whichever family found
    # it; a family's class decides how a row is PRICED, never whether the
    # pilot can see a wall.
    cliff = span > 0.0 and (mag / span) > law["cliff_grade"]
    if cls == "grade_break" and both_rolled:
        return COCKPIT_MOTION, "grade_break"
    if cls != "step" and cliff:
        if over_motion:
            return COCKPIT_MOTION, "cliff"
        if over_visual:
            in_view, _why = cockpit_in_view(
                geometry, getattr(row, "lat", None),
                getattr(row, "lon", None))
            if in_view:
                return COCKPIT_VISUAL, "cliff"
            return COCKPIT_REPORT, "beyond_view"
    if cls == "step":
        if span > law["weld_tol_m"] and not cliff:
            # 12ad: the row is a SLOPE.  Reported with WHICH threshold it
            # would have crossed had it been welded, so the count the
            # ruling moved stays visible instead of vanishing into a total.
            return COCKPIT_REPORT, ("spanned_over_motion" if over_motion
                                    else "spanned_over_visual" if over_visual
                                    else "spanned")
        # §31 (7) THE CLIFF ESCAPE (owner RULINGS 2026-09-12af): a spanned
        # row steeper than the design surface's own bank is a CUT or a
        # RISE, not ground, and returns to the bucket it would have had
        # welded — under its own name, so the reader can see which of the
        # critical rows are cliffs rather than joints.  It restores the
        # BUCKET, never the threshold: a 0.4 m cliff is still under
        # ``visual_m`` and still invisible.
        step_why = "cliff" if (cliff and span > law["weld_tol_m"]) else None
        if over_motion:
            return COCKPIT_MOTION, step_why or "step_on_pavement"
        if over_visual:
            in_view, why = cockpit_in_view(
                geometry, getattr(row, "lat", None), getattr(row, "lon", None))
            if in_view:
                return COCKPIT_VISUAL, step_why or why
            return COCKPIT_REPORT, "beyond_view"
        return COCKPIT_REPORT, ("under_motion" if both_rolled
                                else "under_visual")
    return COCKPIT_REPORT, cls


def cockpit_block(rows_by_family, *, geometry: Optional[dict] = None,
                  law: Optional[dict] = None, worst: int = 5) -> dict:
    """THE COCKPIT BLOCK over a census's OWN rows — §31 (6).

    ``rows_by_family`` is ``{family key: [row, ...]}`` — a ``run_checks``
    ``family_out`` (the ``_``-prefixed keys are ignored, and
    ``_cockpit_geometry`` is picked up from it when ``geometry`` is not
    passed) or the harness census's own already-exempt-filtered view of the
    same dict.  The registered STEP EXEMPTIONS are applied here either way.  Returns the two
    critical buckets with count / worst / coordinate, the REPORT bucket by
    family, and the frame the ranges were read in.

    THE PARTITION IS ASSERTED HERE, in production: the three buckets must
    add to the rows handed in.  A block whose numbers do not add up to the
    census printed beside it is the two-instruments trap inside one report,
    and the whole claim of this block is that it re-reads the census's rows
    rather than measuring again.
    """
    law = law or cockpit_law()
    if geometry is None:
        geometry = rows_by_family.get("_cockpit_geometry")
    buckets: Dict[str, list] = {b: [] for b in COCKPIT_BUCKETS}
    reasons: Dict[str, Counter] = {b: Counter() for b in COCKPIT_BUCKETS}
    by_family: Dict[str, Dict[str, int]] = {}
    n_in = 0
    unlocated = 0
    exempt = 0
    for key, _title, _bucket in LAW_FAMILIES:
        rows = list(rows_by_family.get(key, ()) or ())
        # THE STEP EXEMPTION comes from the law register (``step_exempt`` /
        # ``STEP_EXEMPTIONS``), never a copy: an exempt row is LAWFUL
        # geometry and is not a cockpit row at all.  Idempotent, so a
        # caller handing in the harness census's already-filtered view and
        # one handing in a raw ``family_out`` classify the same population.
        if key in STEP_EXEMPT_FAMILIES:
            before = len(rows)
            rows = [r for r in rows if not step_exempt(r)]
            exempt += before - len(rows)
        n_in += len(rows)
        tally = by_family.setdefault(key, {b: 0 for b in COCKPIT_BUCKETS})
        for r in rows:
            b, why = cockpit_classify(key, r, law=law, geometry=geometry)
            buckets[b].append((key, r, why))
            reasons[b][why] += 1
            tally[b] += 1
            if why == "unlocated":
                unlocated += 1
    got = sum(len(v) for v in buckets.values())
    if got != n_in:
        raise SystemExit(
            f"REFUSING: the cockpit block does not partition the census's "
            f"own rows ({got} classified, {n_in} handed in) — the block and "
            f"the census beside it would describe two populations")

    def _pack(b: str) -> dict:
        rows = sorted(buckets[b], key=lambda kr: -row_magnitude(kr[1]))
        w = rows[0] if rows else None
        return {
            "n": len(rows),
            "by_family": {k: v for k, v in
                          sorted(Counter(q[0] for q in rows).items())},
            "reasons": dict(sorted(reasons[b].items())),
            "worst_m": round(row_magnitude(w[1]), 3) if w else None,
            "worst_family": w[0] if w else None,
            "worst_roles": "|".join(sorted(row_roles(w[1]))) if w else None,
            "worst_lat": getattr(w[1], "lat", None) if w else None,
            "worst_lon": getattr(w[1], "lon", None) if w else None,
            "worst_over_m": (round(float(getattr(w[1], "distance_m", 0.0)
                                         or 0.0), 2) if w else None),
            "welded": sum(1 for q in rows
                          if float(getattr(q[1], "distance_m", 0.0) or 0.0)
                          <= law["weld_tol_m"]),
            "top": [{"family": k,
                     "m": round(row_magnitude(r), 3),
                     "over_m": round(float(getattr(r, "distance_m", 0.0)
                                           or 0.0), 2),
                     "roles": "|".join(sorted(row_roles(r))),
                     "side": row_side(r),
                     "why": why,
                     "lat": getattr(r, "lat", None),
                     "lon": getattr(r, "lon", None)}
                    for k, r, why in rows[:worst]],
        }

    return {
        "ruling": COCKPIT_RULING,
        "rows": n_in,
        "motion_step_m": law["motion_step_m"],
        "visual_m": law["visual_m"],
        "approach_km": law["approach_km"],
        "approach_half_width_m": law["approach_half_width_m"],
        "runway_view_half_width_m": law["runway_view_half_width_m"],
        "rolled_on": sorted(law["rolled_on"]),
        "boundary_rings": (len(geometry["boundary_rings"]) if geometry
                           else None),
        #: §31 (2): the runways the corridor was derived from, and the
        #: corridors themselves (two per runway).  ZERO corridors is a
        #: FINDING, printed as one — the retired disc could never be zero
        #: and so could never say "this patch has no runway geometry".
        "runway_axes": len(geometry["runway_axes"]) if geometry else None,
        "approach_corridors": (len(geometry["corridor"]) if geometry
                               else None),
        #: §29 (7): the runway lateral bands, one per runway axis.
        "runway_bands": (len(geometry["runway_band"])
                         if geometry and geometry.get("runway_band") is not None
                         else None),
        "unlocated_rows": unlocated,
        "step_exempt_rows": exempt,
        "weld_tol_m": law["weld_tol_m"],
        "cliff_grade": law["cliff_grade"],
        COCKPIT_MOTION: _pack(COCKPIT_MOTION),
        COCKPIT_VISUAL: _pack(COCKPIT_VISUAL),
        COCKPIT_REPORT: _pack(COCKPIT_REPORT),
        "report_by_family": {k: v[COCKPIT_REPORT]
                             for k, v in by_family.items()
                             if v[COCKPIT_REPORT]},
        "by_family": by_family,
    }


def _cockpit_where(d: dict) -> str:
    lat, lon = d.get("worst_lat"), d.get("worst_lon")
    if lat is None or lon is None:
        return "no coordinate"
    return f"{float(lat):.7f},{float(lon):.7f}"


#: How each cockpit reason reads in the block, so a critical bucket names
#: WHAT its rows are rather than leaving the reader to subtract counts.
#: (Round 3 printed "N a forbidden grade BREAK" for N cliffs, because the
#: line took a residual instead of the tally.)
COCKPIT_REASON_TEXT: Dict[str, str] = {
    "step_on_pavement": "a WELDED step between two rolled-on faces",
    "grade_break": "a forbidden grade BREAK, which carries no span test",
    "cliff": "a CLIFF steeper than the design surface's own bank, judged "
             "as if welded (§31 (7))",
    "taxi": "inside the airport boundary",
    "approach": "in the approach corridor",
    "unlocated": "carrying no coordinate, so read as IN VIEW",
}


def _cockpit_why(b: dict, c: dict) -> str:
    """One critical bucket's REASON TALLY — never an arithmetic residual."""
    parts = [f"{n} {COCKPIT_REASON_TEXT.get(k, k)}"
             for k, n in sorted(b["reasons"].items(), key=lambda q: -q[1])]
    return (f"{b['welded']} between WELDED neighbours <= "
            f"{c['weld_tol_m']:g} m apart"
            + ("; " + ", ".join(parts) if parts else ""))


def cockpit_block_lines(c: dict) -> List[str]:
    """The COCKPIT block as the lines every reader prints — ONE
    implementation, called by ``tools/harness/census.py``, by this
    module's CLI and by the pytest fixtures."""
    mo, vi, re_ = c[COCKPIT_MOTION], c[COCKPIT_VISUAL], c[COCKPIT_REPORT]
    frame = (f"boundary {c['boundary_rings']} ring(s)"
             if c.get("boundary_rings") else "NO boundary ring in the patch "
             "— the approach corridor alone decides view")
    corr = (f"{c['approach_corridors']} approach corridor(s) off "
            f"{c['runway_axes']} runway axis/axes"
            if c.get("approach_corridors") else
            "NO approach corridor: the patch carries no runway geometry, so "
            "only the boundary decides view")
    corr += (f"; {c['runway_bands']} runway lateral band(s)"
             if c.get("runway_bands") else "")
    out = [
        f"--- COCKPIT (owner RULINGS {c['ruling']}: what the pilot feels, "
        f"what he sees, and what is report) ---",
        f"  frame: motion {c['motion_step_m']:g} m on rolled-on pavement "
        f"({', '.join(c['rolled_on'])}); visual {c['visual_m']:g} m within "
        f"the boundary or THE APPROACH CORRIDOR "
        f"({c['approach_km']:g} km beyond each runway threshold along the "
        f"extended centreline, "
        f"{c['approach_half_width_m']:g} m to each side — owner "
        f"2026-09-12al) or THE RUNWAY LATERAL BAND "
        f"({c.get('runway_view_half_width_m', 0):g} m each side of every "
        f"runway axis — owner 2026-09-13bm); a "
        f"SPANNED row steeper than {c['cliff_grade']:g} "
        f"(1:{1.0 / c['cliff_grade']:.2g}, the design surface's own bank) "
        f"is a CLIFF and is judged as if welded; "
        f"{frame}; {corr}; {c['rows']} census row(s) classified"
        + (f", {c['unlocated_rows']} with no coordinate (read as IN VIEW)"
           if c.get("unlocated_rows") else ""),
        f"  CRITICAL motion: {mo['n']}"
        + (f" ({_cockpit_why(mo, c)})"
           f" — worst {mo['worst_m']:.3f} m over {mo['worst_over_m']:g} m  "
           f"{mo['worst_family']} [{mo['worst_roles']}]  at "
           f"{_cockpit_where(mo)}"
           if mo["n"] else " (none: no WELDED step over "
           f"{c['motion_step_m']:g} m between two rolled-on faces, no "
           f"forbidden grade break)"),
    ]
    for r in mo["top"][1:]:
        out.append(f"      {r['m']:8.3f} m over {r['over_m']:7.2f} m  "
                   f"{r['family']} [{r['roles']}] {r['why']}  "
                   f"at {r['lat']},{r['lon']}")
    out.append(
        f"  CRITICAL visual: {vi['n']}"
        + (f" ({_cockpit_why(vi, c)})"
           f" — worst {vi['worst_m']:.3f} m over {vi['worst_over_m']:g} m  "
           f"{vi['worst_family']} [{vi['worst_roles']}]  at "
           f"{_cockpit_where(vi)}"
           if vi["n"] else f" (none: no WELDED cut, rise, seam or tear "
           f"over {c['visual_m']:g} m in view)"))
    for r in vi["top"][1:]:
        out.append(f"      {r['m']:8.3f} m over {r['over_m']:7.2f} m  "
                   f"{r['family']} [{r['roles']}] {r['why']}  "
                   f"at {r['lat']},{r['lon']}")
    if vi["n"]:
        out.append("      in view by: "
                   + (", ".join(f"{k} {v}" for k, v
                                in vi["reasons"].items()) or "-"))
    sp = re_["reasons"]
    n_sp_m = sp.get("spanned_over_motion", 0)
    n_sp_v = sp.get("spanned_over_visual", 0)
    out.append(f"  REPORT: {re_['n']} row(s) — centimetres, the invisible "
               f"(§31 (4)) and the SLOPES: {sp.get('spanned', 0) + n_sp_m + n_sp_v}"
               f" step-family row(s) read SPANNED over more than "
               f"{c['weld_tol_m']:g} m, of which {n_sp_m} would be over the "
               f"motion threshold and {n_sp_v} over the visual one if they "
               f"were welded (owner RULINGS 2026-09-12ad: a height "
               f"difference over a long run is a SLOPE, judged by its cap). "
               f"By family:")
    for k, n in sorted(re_["by_family"].items(), key=lambda q: (-q[1], q[0])):
        out.append(f"      {n:6d}  {k}")
    if not re_["by_family"]:
        out.append("      (none)")
    return out


def stamp_relaxed_rows(rows: List[Violation], relaxed_rows: list, ll_to_m,
                       tag: str = RELAXED_OUT_OF_SCOPE) -> int:
    """THE RELAXED-CAP PRICING (spawner ruling 04x-2; RULINGS 2026-09-04t(1)).

    ``relaxed_rows`` is the sidecar publication of ``auto_patch_v2.solve.
    relax`` (``pipeline.build.relaxed_publication``): per relaxed row its
    ``kind`` (``diff`` — a chord at ``cap_after``; ``linear`` — a metre
    ``slack_m``; ``pad`` — ONE PLANE of ``slope``) and the lat/lon
    identities ``ll`` of its vertices.  A census pair row whose two
    endpoints ARE a relaxed chord's / frontage's vertices, or both lie on
    one relaxed pad, is re-priced at the relaxed cap: within it the row is
    stamped ``out_of_scope = RELAXED_OUT_OF_SCOPE`` (reported under the
    heading, never adjudicated); over it the row stays a violation.  The
    join is by the emitted node identity (the same 11-dp key the solve
    published, projected through the census's own ``ll_to_m``) — never a
    proximity semantic.  Returns the number of rows stamped."""
    def key(x: float, y: float) -> Tuple[int, int]:
        return (int(round(x * 1000.0)), int(round(y * 1000.0)))

    pairs: Dict[frozenset, Tuple[str, float, Optional[float]]] = {}
    pads: List[Tuple[set, float]] = []
    for rec in relaxed_rows:
        try:
            kind = rec["kind"]
            lls = [key(*ll_to_m(float(a), float(b))) for a, b in rec["ll"]]
        except (KeyError, TypeError, ValueError):
            continue
        if kind == "pad":
            pads.append((set(lls), float(rec.get("slope") or 0.0)))
        elif kind == "diff" and len(lls) == 2 and rec.get("cap_after") is not None:
            # the SOLVE's own metric for the pair (a route pair's d is the
            # ROUTE distance, 04o/04q-1; the census reads the direct one):
            # the relaxed budget is cap_after x THAT distance — HECA
            # 2026-09-05: 0.98 m over 53.5 m direct / 60.3 m route,
            # relaxed to 1.63 %: lawful at 0.98, a row at 0.87
            d_rec = rec.get("distance_m")
            pairs[frozenset(lls)] = ("diff", float(rec["cap_after"]),
                                     None if d_rec is None else float(d_rec))
        elif kind == "linear" and len(lls) == 2:
            pairs[frozenset(lls)] = ("linear", float(rec.get("slack_m") or 0.0), None)
    if not pairs and not pads:
        return 0
    n = 0
    for v in rows:
        if v.out_of_scope is not None:
            continue
        found = None
        for pa, pb in ((v.pt_a, v.pt_b),
                       (ll_to_m(*v.pt_a), ll_to_m(*v.pt_b))):
            # published-edge families carry lat/lon endpoints, the ring
            # families metres: try the metre reading first, then the
            # projected one — a metre pair read as lat/lon lands nowhere
            ka, kb = key(*pa), key(*pb)
            if ka == kb:
                continue
            hit = pairs.get(frozenset((ka, kb)))
            if hit is not None:
                found = hit
                break
            for verts, slope in pads:
                if ka in verts and kb in verts:
                    found = ("pad", slope, None)
                    break
            if found is not None:
                break
        if found is None:
            continue
        kind, val, d_rec = found
        dist = float(v.distance_m)
        de = abs(float(v.de_m))
        if kind == "diff":
            lawful = de <= val * (dist if d_rec is None else d_rec) + ELEV_ROUNDING_NOISE_M
        elif kind == "pad":
            lawful = de <= val * dist + ELEV_ROUNDING_NOISE_M
        else:
            cap = (float(v.cap_pct) / 100.0) if v.cap_pct is not None else \
                (float(v.grade_pct) - float(v.excess_pct)) / 100.0
            lawful = de - cap * dist <= val + ELEV_ROUNDING_NOISE_M
        if lawful:
            v.out_of_scope = tag
            n += 1
    return n


def run_checks(
    osm_path: Path,
    max_grade_pct: float = 1.5,
    proximity_m: float = SHARED_VERTEX_TOL_M,
    edge_search_m: float = 5.0,
    edge_step_m: float = 0.5,
    top_n: int = 10,
    taxi_axes_ll: Optional[list] = None,
    routes_ll: Optional[list] = None,
    quiet: bool = False,
    anchor: Optional[Tuple[float, float]] = None,
    seam_pins_ll: Optional[list] = None,
    pad_airside_renode_ll: Optional[list] = None,
    jetway_strips_ll: Optional[list] = None,
    # RULINGS 2026-11-25g: the terminal frontages and their bands
    terminal_frontages_ll: Optional[list] = None,
    platforms_ll: Optional[list] = None,
    hard_conflict_ll: Optional[list] = None,
    seam_half_width_m: Optional[float] = None,
    # §40 (2) as amended (owner RULINGS 2026-09-13dd): each runway's own
    # axis and half width, and the shoulder's transverse maximum — the
    # line the SOLVE drew between runway and shoulder
    runway_axes_ll: Optional[list] = None,
    shoulder_transverse_max: Optional[float] = None,
    shoulder_taxi_crossings_ll: Optional[list] = None,
    # §50.1 (4) (owner RULINGS 2026-09-18d (3) / 18f): per runway, the
    # EFFECTIVE longitudinal cap the build priced it at
    runway_caps: Optional[list] = None,
    shore_edges_ll: Optional[list] = None,
    # §37 (11) (7): the natural-shore wedges (sidecar ``natural_shore``)
    natural_shore_ll: Optional[list] = None,
    # OWNER RULINGS 2026-10-02ag (2): the strip tie withdrawn under a ribbon
    road_cap_governs_ll: Optional[list] = None,
    # RULINGS 2026-10-15j: the end-area lip vertices the end laws yield on
    end_profile_yields_ll: Optional[list] = None,
    # §33 (6): per signature-B corridor, the object's wall line (lat/lon
    # ring) and its AUTHORED floor — the witness both new families price
    object_cuts_ll: Optional[list] = None,
    # RULINGS 2026-10-26k: the cuts a pack portal pins (runway-strip exempt)
    portal_cuts_ll: Optional[list] = None,
    mesh_edges_ll: Optional[list] = None,
    face_holes_ll: Optional[dict] = None,
    face_sides: Optional[dict] = None,
    crown_drops_ll: Optional[list] = None,
    pad_relief_ll: Optional[list] = None,
    road_route_frame_ll: Optional[list] = None,
    lot_neck_pairs_ll: Optional[list] = None,
    road_coverage_join_ll: Optional[list] = None,
    deck_anchors: Optional[list] = None,
    pack_bridge_under_deck: Optional[list] = None,
    deck_floor_pinch: Optional[list] = None,
    wall_lines: Optional[list] = None,
    ground_envelope: Optional[list] = None,
    crown_centerline_ll: Optional[list] = None,
    pair_caps_ll: Optional[list] = None,
    station_caps_ll: Optional[list] = None,
    terrace_joints_ll: Optional[list] = None,
    fan_ramp_zones_ll: Optional[list] = None,
    apron_lattice_edges_ll: Optional[list] = None,
    airside_no_step_edges_ll: Optional[list] = None,
    interior_zones_ll: Optional[list] = None,
    disconnected_rings_ll: Optional[list] = None,
    basin_facilities: Optional[list] = None,
    channel_facilities: Optional[list] = None,
    eat_rects: Optional[list] = None,
    pad_cluster_mismatch: Optional[list] = None,
    ruleset: Optional[str] = None,
    xsection_spans: Optional[list] = None,
    stretches_ll: Optional[list] = None,
    family_out: Optional[dict] = None,
    relaxed_rows: Optional[list] = None,
    apron_tier: Optional[dict] = None,
    yielded_rows: Optional[list] = None,
    late_stage: Optional[dict] = None,
) -> Tuple[List[Violation], List[Violation], List[EdgeStep]]:
    """``taxi_axes_ll`` (the builder's APT.DAT taxi centerlines as
    ``[(latlon_points, cL, cT), …]``) supplies the within-shape grade graph's
    CENTERLINES (spine membership + per-letter cap), sourced from
    ``layout.apt_taxi_centerlines`` and passed as lat/lon so the audit's
    mean-centred meter frame matches; ``routes_ll`` supplies the chained ROUTES
    for the anisotropic spine-arc decomposition (``grade_graph``).  Re-deriving
    centerlines from the OSM would diverge from the apt.dat geometry the builder
    actually used — do not.

    ``seam_pins_ll`` (sidecar ``seam_pins``, ``[[lat, lon], …]``): the exact
    tile-seam DEM-pin vertices the solver graded to.  When given, ONLY nodes
    coincident with a pin are seam-flagged — pin↔pin pairs skip, pin↔free
    pairs check at the shape's body cap — matching the solver's law reading
    (user 2026-07-04, "treat the seam like a runway edge or building").
    Without it the legacy 400 m blanket zone applies (old patches).

    ``mesh_edges_ll`` (sidecar ``mesh_edges``, ``[[[lat, lon], [lat, lon]],
    …]``): the SOLVER's junction triangle-mesh edges, consumed 1:1 for the
    JUNCTION MESH RULE so emit-time ring repairs can't make this reader's
    Delaunay differ from the one the solver graded to.  Without it the mesh
    is re-triangulated from the emitted ring (old patches — stricter, and
    cm-noisy where emit repaired a junction ring).
    """
    _CROWN_UNKNOWN_PAIRS.clear()
    _TAXI_BOX_STATS.clear()
    _LIFTED_CAP_STATS.update(pairs=0, ways=0)          # §34 (9)
    _RUNWAY_CAP_STATS.update(pairs=0, ways=0, looser=0, stricter=0)   # §50 Y20
    _TAXI_YIELD_STATS.update(pairs=0, ways=0)                         # 30ah (1)
    _APRON_PREF_STATS.clear()
    # REGION RULESET (phase B).  ``ruleset`` is the SIDECAR's key — the
    # authority the build actually ran under.  The census NEVER re-derives
    # it from the ICAO identifier: production emits what it did, and the
    # validator judges the same law (the two-instruments discipline
    # applied to authority).  A patch predating the split has no key; the
    # default then applies and is announced.
    _active = _set_active_ruleset(ruleset)
    global _ACTIVE_RUNWAY_AXES
    _ACTIVE_RUNWAY_AXES = runway_axes_ll
    global _ACTIVE_RUNWAY_CURVE_RATE
    _ACTIVE_RUNWAY_CURVE_RATE = _runway_curve_rates(runway_caps)
    global _ACTIVE_RUNWAY_YIELD_CAP
    _ACTIVE_RUNWAY_YIELD_CAP = _runway_yield_caps(runway_caps)

    # PER-FAMILY CENSUS (see ``LAW_FAMILIES``).  When ``family_out`` is a
    # dict, every family records its OWN rows here as it is produced — so a
    # census never has to re-derive the split by monkeypatching private
    # functions or by slicing the printed report, which is how per-lane
    # wrappers lost families.  ``family_out is None`` (the default) is a
    # no-op: the returned lists are byte-identical either way.
    def _fam(key: str, rows):
        if family_out is not None:
            family_out[key] = list(rows)
        return rows

    if family_out is not None:
        # BOTH, never one: ``_ruleset_declared`` is what the patch's sidecar
        # says the BUILD ran under (None ⇒ the patch predates the FAA/ICAO
        # split), ``_ruleset_active`` is what this run judged in.  Reporting
        # only the active key would silently present the default as a
        # declaration — the same authority-frame error the sidecar exists
        # to prevent.
        family_out["_ruleset_declared"] = ruleset
        family_out["_ruleset_active"] = _active
        # THE APRON PREFERENCE FIGURE (RULINGS 2026-09-06w): filled by
        # ``_check_within_shape`` below on a patch carrying ``apron_tier``;
        # the same dict object, so the reader sees the final tally
        family_out["_apron_over_preference"] = _APRON_PREF_STATS
    if not quiet:
        # NUMBERS AND FRAMES, never a cause.  The old line said the patch
        # "predates the FAA/ICAO split" and told the reader to rebuild —
        # a cause this code never verifies (an emitter bug or a truncated
        # write produce the same absent key) plus an instruction.  What is
        # verified: what the sidecar declared, what this run judged in,
        # and where the active value came from.
        if ruleset:
            print(f"  (ruleset declared={ruleset!r} active={_active!r} "
                  f"source=SIDECAR)")
        else:
            print(f"  (ruleset declared=None active={_active!r} "
                  f"source=DEFAULT — no 'ruleset' key in the sidecar)")

    open_features: Dict[str, List[Way]] = {}
    nodes, ways = _parse_osm(osm_path, feature_out=open_features)
    tag_face_sides(ways, face_sides)
    # ROLE-LESS FEATURE WAYS SIDE WITH THEIR HOST (lead ruling 2026-08-07),
    # resolved ONCE, before any check runs — so the ONE cap resolver and
    # the ONE side partition both see the host role rather than falling
    # through to the caller's default cap and to airside.
    _feature_hosts = resolve_feature_hosts(
        ways, [w for v in open_features.values() for w in v])
    if _feature_hosts and not quiet:
        _dups = sum(1 for h in _feature_hosts.values() if h["duplicate"])
        print(f"  role-less feature ways: {len(_feature_hosts)} sided with "
              f"their host shape ({_dups} whose host COVERS their geometry "
              f"— rows adjudicated 'role_less_host_duplicate')")
    if family_out is not None:
        family_out["_feature_hosts"] = _feature_hosts
    census_to_m = _ll_to_m_factory(nodes, anchor=anchor)
    # ONE READER FRAME, THE ENGINE'S METRIC (#772, RULINGS 2026-10-15h):
    # every family measures plan distance in the transverse-Mercator frame
    # the generators state their bounds in — the census's spherical
    # equirectangular is 0.1-0.7 % off it, so a row held exactly at its
    # bound read as a breach.  Every row goes back to the census frame at
    # the end (``_rows_to_census_frame``): joins and ``site_m`` unchanged.
    ll_to_m, _to_census = _engine_metric(census_to_m)
    # THE COCKPIT FRAME's two RANGES (§31 (2)), taken off the SAME parsed
    # patch every family below is read from — the boundary rings and the
    # runway geometry, never a second read of the file.  In the CENSUS
    # frame: the classifier reads the rows after they are mapped back.
    # Published through ``family_out`` so the census, this module's CLI
    # and the fixtures classify in one frame.
    if family_out is not None:
        family_out["_cockpit_geometry"] = cockpit_geometry(
            ways, nodes, census_to_m)
    # CAP BY EDGE PORTION (owner RULINGS 2026-09-04t-2): mark every
    # apron-adopting way's long shared runs ONCE, before any check, so the
    # within-shape, cross-shape and step readers price one reading.
    mark_apron_edge_portions(ways, nodes, ll_to_m)
    vertices, edges = _build_vertex_edge_tables(nodes, ways, ll_to_m)
    max_grade = max_grade_pct / 100.0
    if seam_pins_ll is not None:
        seam_nids = _seam_nids_from_pins(nodes, seam_pins_ll)
    else:
        seam_nids = _seam_nids(nodes)

    # Convert apt.dat centerlines (lat/lon) into the audit's meter frame.
    taxi_axes = _axes_to_m(taxi_axes_ll, ll_to_m)

    def _pv(*a, **k):
        if not quiet:
            _print_violations(*a, **k)

    def _ps(*a, **k):
        if not quiet:
            _print_steps(*a, **k)

    if not quiet:
        print(f"=== Grade validation: {osm_path} ===")
        n_with_elev = sum(1 for v in vertices if v.elev is not None)
        print(f"  ways: {len(ways)} | vertices: {len(vertices)} "
              f"({n_with_elev} with elevation) | edges: {len(edges)} "
              f"| seam vertices: {len(seam_nids)}")

    # Sidecar mesh edges arrive as lat/lon; convert to this audit's meter
    # frame (both endpoints of a shared solver vertex serialize to the same
    # rounded lat/lon, so vertex identity survives the conversion).
    mesh_edges_m = None
    if mesh_edges_ll:
        mesh_edges_m = [(ll_to_m(*edge[0]), ll_to_m(*edge[1]))
                        for edge in mesh_edges_ll]
    # THE FACE HOLES (sidecar ``face_holes``, RULINGS 2026-09-05ae(1)): per
    # ``shapeID``, the holes of the face in this audit's metre frame — the
    # visibility polygon a soft shape's chords must stay inside.
    face_holes_m = None
    if face_holes_ll:
        face_holes_m = {str(k): [[ll_to_m(*pt) for pt in ring] for ring in rings]
                        for k, rings in face_holes_ll.items()}
    # TAXIWAY STRETCHES (sidecar ``stretches``, RULINGS 2026-09-04y): the
    # per-stretch centrelines in this audit's metre frame, each with its
    # cap and its ring-node identities (rounded lat/lon, the sidecar's
    # own identity join) for the JUNCTION STRETCH CAPS reading.
    stretches_m = _stretches_to_m(stretches_ll, nodes, ll_to_m)
    # THE SHORT-CHORD BOX (RULINGS 2026-09-06q (1)), keyed on the v2
    # sidecar's ``stretches``: a v1 patch (no key) builds none.
    taxi_box = (_StretchBox(stretches_ll, ll_to_m, runway_edge_tie_law())
                if stretches_ll else None)

    # SPINE CROWN drop field (sidecar ``crown_drops``, part 30): the
    # within-shape law re-centres every pair's budget on the designed
    # crown target (grade_law.crown_pair_offset) — the SAME field the
    # solver built to.  Absent ⇒ offsets 0 (uncrowned/old patches).
    crown_by_nid = _crown_drops_by_nid(nodes, crown_drops_ll or [])
    # THE PAD'S RELIEF TARGET (owner RULINGS 2026-09-11j / 11l (2)): the
    # per-vertex field the pad's flatness is read AGAINST, so the census
    # and ``verify/pads.pad_flat`` measure one pad on one level plane.
    pad_relief_by_nid = _pad_relief_by_nid(nodes, pad_relief_ll or [])
    # §37 (7) THE ROAD'S ROUTE FRAME (owner RULINGS 2026-09-13av)
    road_frame_by_nid = _road_frame_by_nid(nodes, road_route_frame_ll or [])
    neck_by_nids = _pair_field_by_nids(nodes, lot_neck_pairs_ll or [])
    # §40 (2) as amended: the SHOULDER vertices, off the solve's own line
    # §50.2 Y20: ref -> the EFFECTIVE cap the build priced that runway at
    _runway_caps_by_ref: Dict[str, float] = {
        str(r["ref"]): float(r["cap"]) for r in (runway_caps or [])
        if isinstance(r, dict) and r.get("ref") and r.get("cap") is not None}
    _shoulder_nids = shoulder_nids(ways, nodes, ll_to_m, runway_axes_ll)
    # RULINGS 2026-10-16a (i): a shoulder vertex a taxi route crosses is
    # the taxiway's pavement — the shoulder's slope does not reach it (the
    # published ``shoulder_taxi_crossings``, the generator's own set)
    if _shoulder_nids and shoulder_taxi_crossings_ll:
        _crossed = {(round(float(a), 9), round(float(b), 9))
                    for a, b, *_c in shoulder_taxi_crossings_ll}
        _shoulder_nids = {n for n in _shoulder_nids
                          if (round(nodes[n][0], 9), round(nodes[n][1], 9)) not in _crossed}
    if _shoulder_nids and not quiet:
        print(f"  runway shoulders (§40 (2)): {len(_shoulder_nids)} vertex(es) "
              f"beyond their runway's half width, priced at "
              f"{100 * (shoulder_transverse_max or 0.0):.1f} % (the shoulder's "
              f"own transverse maximum), not the runway's")
    if road_frame_by_nid and not quiet:
        print(f"  road route frame (§37 (7)): {len(road_frame_by_nid)} road "
              "vertex(es) — pairs priced ALONG THE ROUTE, never the chord")
    if pad_relief_by_nid and not quiet:
        print(f"  pad relief target: {len(pad_relief_by_nid)} pad vertex(es) "
              "read on their pad's LEVEL PLANE (11j)")
    if crown_by_nid and not quiet:
        print(f"  crown drop field: {len(crown_by_nid)} node(s) crowned")
    # CROWN CENTERLINE nids (Phase 0 hotfix): runway ridge vertices the
    # interior cross-edge crown inserted — skipped from the runway within-shape
    # all-pairs plane law (governed by the spine profile check instead).
    crown_centerline_nids = _crown_centerline_nids(
        nodes, crown_centerline_ll or [])
    if crown_centerline_nids and not quiet:
        print(f"  crown centerline: {len(crown_centerline_nids)} ridge "
              f"node(s) exempt from the runway plane all-pairs check")

    # APRON TERRACE LAW (owner 2026-08-04, spec §5): the DECLARED joints,
    # in this audit's metre frame.  Empty for every patch built without
    # the law — every check below is then byte-identical to before.
    terrace_joints_m = _terrace_joints_to_m(terrace_joints_ll, ll_to_m)
    # Index-aligned with ``terrace_joints_m`` (spec Amendment 3): the
    # emitter's own per-point "is this stretch carried?" flags.
    terrace_carried = _terrace_joint_carried_flags(terrace_joints_ll)
    # The declared WALL steps (owner RULINGS 2026-10-15b) the zone-strip
    # step families read across a wall line.
    declared_walls = DeclaredWallSteps(terrace_joints_ll, ll_to_m)
    if terrace_joints_m and not quiet:
        print(f"  apron terraces: {len(terrace_joints_m)} declared "
              f"joint(s) (within-pairs crossing one are judged by the "
              f"step law)")

    # THE DECLARED BASIN FACILITIES (spec ``docs/specs/
    # tunnel-trench-law-and-basin-floor-spec.md`` §1): the floor→rim drop
    # each open pit declares, which its own trench contacts are priced
    # against.  Empty for every patch built without the basin law, so
    # every count below is byte-identical on one.
    channel_declared = _channel_facilities_declared(channel_facilities)
    if channel_declared and not quiet:
        print(f"  open channels: {len(channel_declared)} declared "
              f"({', '.join(c for c, *_r in channel_declared[:6])}"
              f"{' …' if len(channel_declared) > 6 else ''}); the floor is judged "
              f"against each channel's OWN profile and the crest against the "
              f"governed cell it edges (§45)")
    basin_declared = _basin_facilities_declared(basin_facilities)
    if basin_declared and not quiet:
        print(f"  basin facilities: {len(basin_declared)} declared "
              f"(floor→rim drops "
              f"{', '.join(f'{d:.2f}' for _f, d, *_r in basin_declared[:6])}"
              f"{' …' if len(basin_declared) > 6 else ''} m; trench "
              f"contacts price against their OWN declared drop)")

    # THE FAN-RAMP LAW (owner RULINGS 21f0980), in this audit's metre
    # frame.  Empty for every patch built without the law.
    fan_ramp_zones_m = _fan_ramp_zones_to_m(fan_ramp_zones_ll, ll_to_m)
    if fan_ramp_zones_m and not quiet:
        _caps = sorted({row[1] for row in fan_ramp_zones_m})
        print(f"  fan ramps: {len(fan_ramp_zones_m)} declared zone(s) at "
              f"{', '.join(f'{c * 100:.0f} %' for c in _caps)} "
              f"(within-apron pairs inside one are judged at the zone cap; "
              f"every movement surface keeps the strict apron cap)")

    # THE DISCONNECTED RINGS (owner RULINGS 2026-08-06, "ONE graph"), in
    # this audit's metre frame.  Empty for every patch built without the
    # law, so every count below is byte-identical to before on one.
    disconnected_rings_m = _disconnected_rings_to_m(disconnected_rings_ll,
                                                    ll_to_m)
    if disconnected_rings_m and not quiet:
        print(f"  disconnected groundside: {len(disconnected_rings_m)} "
              f"ring(s) the route graph does not reach (NOT SOLVED by "
              f"ruling; rows inside one are reported and adjudicated "
              f"OUT OF SCOPE, never dropped)")

    # THE BACK-EDGE ZONES (owner ruling RULINGS 2026-08-24), converted to
    # this reader's metre frame.  A patch predating the rescope has no key,
    # reads ``None``, and every apron pair inside the 60 m body gate is
    # then STRICT — the conservative direction, never a looser one.
    interior_zones_m = [
        [ll_to_m(float(la), float(lo)) for (la, lo) in ring]
        for ring in (interior_zones_ll or []) if len(ring) >= 3]
    # THE ROAD CROSS-SECTION (RULINGS 2026-08-25g) rides the SAME pair
    # walk: one enumeration, split by the law's own classifier into the
    # along-road rows (``within_shape``) and the across-road rows.
    _road_xsec_rows: List[Violation] = []
    _taxi_box_rows: List[Violation] = []
    # spec §55 (15) rule B: the last stage's unknowns and its floor
    _late_unknown = late_stage_unknown_nodes(ways, late_stage)
    _late_floor_m = late_stage_floor_m(late_stage)
    # RULINGS 2026-10-08d (2): the misfit pads' frontage contacts and the floor
    _weld_nodes = weld_widened_nodes(nodes, platforms_ll)
    if _weld_nodes and not quiet:
        print(f"  pad weld (08d (2)): {len(_weld_nodes)} frontage contact node(s) where the "
              f"pavement gave to weld (worst {max(_weld_nodes.values(), default=0.0):.3f} m), "
              f"each on the pavement pairs naming it; {len(_weld_nodes.faces)} node(s) on a "
              f"widened face (worst +{100.0 * max(_weld_nodes.faces.values(), default=0.0):.2f} pp)")
    if _late_unknown and not quiet:
        print(f"  last stage (§55 (15)): {len(_late_unknown)} unknown node(s), "
              f"floor {_late_floor_m:g} m on unknown|unknown pairs")
    within = _fam("within_shape", _check_within_shape(
        ways, nodes, ll_to_m, max_grade, seam_nids=seam_nids,
        taxi_axes=taxi_axes, routes_ll=routes_ll,
        mesh_edges_m=mesh_edges_m, crown_by_nid=crown_by_nid,
        crown_centerline_nids=crown_centerline_nids,
        pair_caps_ll=pair_caps_ll, terrace_joints_m=terrace_joints_m,
        fan_ramp_zones_m=fan_ramp_zones_m,
        interior_zones_m=interior_zones_m,
        transverse_road_out=_road_xsec_rows,
        stretches_m=stretches_m, face_holes_m=face_holes_m,
        taxi_box=taxi_box, taxi_box_out=_taxi_box_rows,
        apron_tier=apron_tier, pad_relief_by_nid=pad_relief_by_nid,
        road_frame_by_nid=road_frame_by_nid,
        neck_by_nids=neck_by_nids,
        shoulder_nid_set=_shoulder_nids,
        shoulder_cap=shoulder_transverse_max,
        runway_caps_by_ref=_runway_caps_by_ref,
        late_unknown=_late_unknown, late_floor_m=_late_floor_m,
        weld_nodes=_weld_nodes))
    # THE BREAK-REGION SPLIT IS DELETED (spec ``docs/specs/kill-half-
    # spec.md`` §2, 2026-08-04).  Pairs touching a solver-declared broken
    # node used to be moved out of the actionable within-shape count into
    # a BREAK-REGION section.  Owner law (docs/RULINGS.md): quarantine is
    # unauthorized and "all counts are full-census, never quarantine-
    # excluded".  Every pair is now counted where it falls; the law's own
    # exemptions still adjudicate what is a violation.
    _pv(f"WITHIN-SHAPE vertex-pair grade > {max_grade_pct}%",
        within, top_n)
    if _CROWN_UNKNOWN_PAIRS and not quiet:
        _n_unk = sum(_CROWN_UNKNOWN_PAIRS.values())
        _by = ", ".join(f"{r} {n}" for r, n in
                        sorted(_CROWN_UNKNOWN_PAIRS.items(),
                               key=lambda kv: (-kv[1], kv[0])))
        print(f"  crown field UNPRICEABLE pairs: {_n_unk} ({_by}) — one "
              f"endpoint carries a declared NONZERO crown drop and the other "
              f"is absent from the sidecar 'crown_drops' field, so the "
              f"designed step is UNKNOWN; each is judged at the most "
              f"favourable step the field is compatible with (a pair over "
              f"cap under EVERY compatible declaration still reports in "
              f"full). Reported, never adjudicated: defaulting the absent "
              f"endpoint to the RIDGE minted 3 rows on the 2026-08-16 HECA "
              f"arm whose raw grades were all under cap. A rising count is a "
              f"DECLARATION gap (crown.extend_field_to_new_ring_nodes not "
              f"reaching a post-solve insert), not a surface defect")

    # ── THE ROAD CROSS-SECTION FAMILY (RULINGS 2026-08-25g) ───────────
    road_xsec = _fam("road_cross_section", _road_xsec_rows)
    _pv(f"ROAD CROSS-SECTION (lateral) grade > "
        f"{SERVICE_ROAD_MAX_TRANSVERSE * 100:g}%", road_xsec, top_n)
    within = within + road_xsec

    # ── THE TAXI SHORT-PAIR BOX FAMILY (RULINGS 2026-09-06q (1) / 06s) ──
    box_rows = _fam(TAXI_BOX_FAMILY, _taxi_box_rows)
    _pv("TAXI SHORT-PAIR BOX (pairs under withdrawn_chord_min_m over "
        "cL*|ds| + cT*|dt|)", box_rows, top_n)
    within = within + box_rows

    plane = _fam("plane_gradient", _check_plane_gradient(
        ways, nodes, ll_to_m, max_grade, seam_nids=seam_nids,
        crown_by_nid=crown_by_nid, pad_relief_by_nid=pad_relief_by_nid))
    # The triangle-plane split went with it (§2): an unresolved triangle
    # is REPORTED (``solve.triangle_plane_disposition``) and its plane
    # violation stays visible here.
    _pv(f"PLANE GRADIENT (triangle surface) > {max_grade_pct}%",
        plane, top_n)
    within = within + plane

    # SPINE-PROFILE VERTICAL CURVE (task 3, user 2026-07-04): the same
    # grade-change rate the solver's fairing pass enforces
    # (``config.TAXIWAY_MAX_GRADE_CHANGE_PER_M``), validated on the
    # emitted profile along each sidecar axis.  Reporter-only (not part
    # of the returned violation lists yet — counts calibrate first).
    #
    # THE LABEL IS LOAD-BEARING (RULINGS 2026-08-06, binding point 1).
    # This count is law-SHAPED but is not a law family: it is not in
    # ``LAW_FAMILIES``, never enters ``family_out``, never reaches
    # ``adjudication``, and is printed only when ``not quiet`` — so the
    # harness census (quiet=True) never sees it and no acceptance gate
    # can act on it.  Printed unlabelled it read exactly like a defect
    # count.  Its known-answer twin is
    # ``tests/test_census_instrument.py::TestSpineCurvatureIsReporterOnly``.
    if taxi_axes and not quiet:
        n_kinks, worst_kink = _check_spine_curvature(
            ways, nodes, ll_to_m, taxi_axes)
        print(f"\n[reporter-only, not a law family, not censused] "
              f"SPINE PROFILE grade-change (vertical curve, "
              f"noise-aware): {n_kinks} kink(s)"
              + (f", worst excess {worst_kink:.4f}/m" if n_kinks else ""))

    # ROUTE-BAND: NOT checked on the OSM patch.  route_field (a parallel
    # per-vertex band on a SEPARATE centerline graph) was retired; the
    # route-band rule is now confirmed in-memory on the ONE graph G by
    # grade_graph_validate.route_band_violations (see
    # docs/grade_law_consolidation_handover.md).  Reconstructing G from the
    # shipped OSM to confirm it here is the remaining "purist OSM-path" follow-up.

    skirt_edges = _fam("runway_end_skirt",
                       _band_road_walls_forgive(
                           _check_runway_end_skirt_edges(ways, nodes, ll_to_m,
                                                         runway_axes_ll,
                                                         road_cap_governs_ll,
                                                         end_profile_yields_ll,
                                                         natural_shore_ll),
                           terrace_joints_ll, ll_to_m))
    _pv("RUNWAY-END PROFILE: ground beyond a runway end outside the "
        "ruleset's end profile (strip cap / near-end cap, 5 % beyond, the "
        "climb surface above, the FAA rate) — RULINGS 2026-10-12q (1)",
        skirt_edges, top_n)
    within = within + skirt_edges

    # APRON TERRACE LAW — the BINDING CONSTRAINT's twin (spec §5b/c/d).
    # A hit on either of these means the emitter's structural guarantee
    # was broken: the round's STOP rule, not a tuning signal.
    joint_route = _fam("terrace_joint_route",
                       _check_terrace_joint_crosses_route(
                           terrace_joints_m, routes_ll, taxi_axes,
                           carried_flags=terrace_carried))
    _pv("APRON TERRACE JOINT crossing a taxi ROUTE (owner 2026-08-04 "
        "binding constraint — a joint may NEVER interrupt a spine "
        "aircraft travel on)", joint_route, top_n)
    within = within + joint_route

    joint_strip = _fam("terrace_joint_strip",
                       _check_terrace_joint_in_runway_strip(
                           terrace_joints_m, ways, nodes, ll_to_m,
                           carried_flags=terrace_carried,
                           exempt=_terrace_joint_strip_exempt(
                               terrace_joints_ll)))
    _pv("APRON TERRACE JOINT inside a RUNWAY STRIP footprint (owner "
        "2026-08-01 — walls at runway edges are NEVER lawful)",
        joint_strip, top_n)
    within = within + joint_strip

    joint_actual = _fam("terrace_actual_step",
                        _check_terrace_actual_step(
                            terrace_joints_m, ways, nodes, ll_to_m,
                            max_grade,
                            _wall_outlines_m(terrace_joints_ll, ll_to_m)))
    _pv("APRON TERRACE ACTUAL step past its DECLARED step (recomputed "
        "from the patch: nearest straddling vertex pairs + the emitted "
        "joint face — never the sidecar's own report fields)",
        joint_actual, top_n)
    within = within + joint_actual

    basin_declaration = _fam(
        "basin_floor_declaration",
        _check_basin_floor_declaration(basin_declared))
    _pv(f"BASIN FACILITY floor DISAGREES with its own body depth (the "
        f"deepest-solid witness against the deck-face population, "
        f"> {_BASIN_FLOOR_DISAGREEMENT_M:.1f} m — the declared floor→rim "
        f"drop this facility's own trench contacts are priced against is "
        f"not evidenced by its geometry)",
        basin_declaration, top_n)
    within = within + basin_declaration

    weld_rows = _fam("pad_airside_weld",
                     _check_pad_airside_weld(ways, nodes, ll_to_m,
                                             _PAD_SLOPE_MAX, _HARD_TOL_M,
                                             pad_relief_by_nid))
    _pv("PAD SHARING AN EDGE WITH AIRSIDE pulled OUT OF PLANE at that "
        "edge (owner RULINGS 2026-09-14ai: \"all pads sharing an edge "
        "with airside must weld smoothly to the airside\" — the airside "
        "is the datum and never yields, and §16g (10) (8) lets the pad "
        "BEND to reach it within `pad_slope_max` — so a row is a pad "
        "whose skirt could NOT reach, named with that edge; the step "
        "across the weld is 0 by construction and is not what this "
        "measures)", weld_rows, top_n)
    within = within + weld_rows

    pcm_rows = _fam("pad_cluster_mismatch",
                    _check_pad_cluster_mismatch(pad_cluster_mismatch))
    _pv("PAD <-> CLUSTER MISMATCH (owner RULINGS 2026-09-14x: \"pads must "
        "match building clusters ... they should match exactly\" — a "
        "`building` pad more than half claimed by two clusters, or a "
        "cluster that is more than half of two pads; a misidentified "
        "shape, never seated over)", pcm_rows, top_n)
    within = within + pcm_rows

    eat_rows = _fam("eat_ceiling", _check_eat_ceiling(eat_rects, nodes, ways))
    _pv("END-AROUND TAXIWAY pavement ABOVE its departure-surface ceiling "
        "(the rect the solve PINNED at end_z + max(0, D - setback)*slope - "
        "tail, read back off the emitted surface — owner RULINGS "
        "2026-09-13j item 2, spec §36)", eat_rows, top_n)
    within = within + eat_rows

    sea_wall = _fam("sea_wall",
                    _check_sea_wall(shore_edges_ll, nodes, ways, ll_to_m))
    _pv("SEA WALL: an emitted edge standing ON the declared shore, named "
        "with its drop to the water, its level and its length (owner "
        "RULINGS 2026-09-15f item 2, spec 37 (11) (2)/(3)/(5)) — reported, "
        "never adjudicated", sea_wall, top_n)
    within = within + sea_wall

    road_join = _fam("road_coverage_join",
                     _check_road_coverage_join(road_coverage_join_ll, nodes, ways))
    _pv("ROAD at the COVERAGE EDGE off the core ribbon it joins (owner "
        "RULINGS 2026-09-13be, spec §37 (9): the core levels the road "
        "OUTSIDE the coverage and not inside it)", road_join, top_n)
    within = within + road_join

    deck_flush = _fam("deck_end_flush",
                      _fam_deck_end_flush.check_deck_end_flush(deck_anchors, nodes, ways))
    _pv("HARD-DECK END LINE off the deck's one zero or its anchor (RULINGS "
        "2026-10-30a (1), 2026-11-03c; deck-end-anchors spec §6: every "
        "station flush within deck_flush_m)", deck_flush, top_n)
    within = within + deck_flush

    pack_under = _fam("pack_bridge_under_deck",
                      _fam_pack_bridge.check_pack_bridge_under_deck(pack_bridge_under_deck))
    _pv("PACK BRIDGE left under a GENERATED deck (RULINGS 2026-11-20a (1): the "
        "pack's bridge or ours, never both)", pack_under, top_n)
    within = within + pack_under

    pinch = _fam("deck_floor_pinch", _fam_deck_pinch.check_deck_floor_pinch(deck_floor_pinch))
    _pv("TRENCH FLOOR pinched to a DECK (#2239: a floor vertex that is airside or "
        "carries the deck's end-edge weld holds the floor at the deck)", pinch, top_n)
    within = within + pinch

    _rims = open_features.get("structure_rim", [])
    walls = _fam("wall_face_step", _fam_wall_face.check_wall_face_step(
        wall_lines, nodes, ways, _rims, ll_to_m))
    _wall_why = _fam_wall_face.not_measured(wall_lines, _rims)
    if family_out is not None and _wall_why:
        family_out["_wall_face_step"] = _wall_why
    if _wall_why and not quiet:
        print(f"  wall_face_step {_wall_why}")
    else:
        _pv("CUT'S DROP outside the pack's WALL (#2356: floor edge 0 to 2 s behind the "
            "face, rim on the wall's outside line)", walls, top_n)
    within = within + walls

    renode = _fam("pad_airside_renode",
                  _check_pad_airside_renode(pad_airside_renode_ll, nodes))
    _pv("AIRSIDE CELL VERTEX minted or deleted BY THE PAD STAGE (§16g "
        "(10) (12), RULINGS 2026-09-16b: the airside cells' geometry and "
        "vertex set are computed BEFORE any pad exists and are never "
        "modified by the pad stage — a pad takes the airside's EXISTING "
        "boundary vertices and adds none.  One row per node; the bar is "
        "0)", renode, top_n)
    within = within + renode

    jstrip = _fam("jetway_strip",
                  _check_jetway_strip(jetway_strips_ll, nodes, ways))
    _pv("JETWAY STRIP vertex off its strip's ONE level, or a CLAMP the "
        "strip projection reported (owner RULINGS 2026-09-18t Q3: UNDER THE "
        "JETWAYS THE APRON STRIP IS LEVEL WITH THE TERMINAL; jetway-strip "
        "spec §2 (6) (a)/(c) — the transition's pairs are within_shape's)",
        jstrip, top_n)
    within = within + jstrip

    flevel = _fam("frontage_level", _fam_frontage_level.check_frontage_level(
        terminal_frontages_ll, nodes, ways))
    _pv("FRONTAGE vertex off its unit's GROUNDSIDE FLOOR (RULINGS 2026-11-25g "
        "(2): the frontage is flat along the building at the groundside floor, "
        "the block datum + the unit's rise; sidecar terminal_frontages band_ll)",
        flevel, top_n)
    within = within + flevel

    prelief = _fam("platform_rim_relief", _check_platform_rim_relief(platforms_ll))
    _pv("PLATFORM rim relief the collar carries (unit-platform spec §4 (5); "
        "RULINGS 2026-09-28a (1): one platform per unit, the welded rim "
        "stays airside's and the collar banks between — REPORT, one row "
        "per platform, de = the max relief against the solved plane)",
        prelief, top_n)
    within = within + prelief
    phold = _fam("pad_frontage_hold", _check_pad_frontage(platforms_ll, True))
    _pv("FLAT-PAD block whose HELD frontage contact stands off its datum by "
        "more than frontage_hold_margin_m (flat-pad spec §1 (2); RULINGS "
        "2026-09-30u) — REPORT, one row per block, de = the worst", phold, top_n)
    within = within + phold
    pinf = _fam("pad_frontage_infeasible", _check_pad_frontage(platforms_ll, False))
    _pv("FLAT-PAD block with UNHELD frontage contacts — a ramp between two "
        "blocks or a contact the mint band could not reach (RULINGS "
        "2026-09-30u (c)) — REPORT, one row per block, de = the worst", pinf, top_n)
    within = within + pinf
    hconf = _fam("hard_conflict", _check_hard_conflict(hard_conflict_ll))
    _pv("HARD law row the pre-solve feasibility LP RELAXED — a conflict "
        "between laws, the lowest-ranked member relaxed (flat-pad spec v2 "
        "§5a; RULINGS 2026-09-30be/30bf: runway > taxi caps > apron cap > "
        "pad hold) — REPORT, one row per relaxed row, de = s_i", hconf, top_n)
    within = within + hconf
    prefused = _fam("platform_refused", _check_platform_refused(platforms_ll))
    _pv("UNIT PAD with NO platform (unit-platform spec §1 (2): the collar's "
        "erosion left no inner ring; the pad keeps its welded plate) — REPORT",
        prefused, top_n)
    within = within + prefused

    seam_resid = _fam("seam_residual",
                      _check_seam_residual(seam_pins_ll, nodes, ways))
    _pv("TILE-SEAM vertex OFF its own DEM sample (the value the solve "
        "PINNED, published per pin — owner RULINGS 2026-09-13ah, spec "
        "§38 (1)/(5): the seam is an anchor everything else grades to)",
        seam_resid, top_n)
    within = within + seam_resid

    # the bank foot is a ROLE-LESS FEATURE way: it never enters ``ways``
    # (``ROLE_LESS_FEATURE_CLASSES`` — it IS the terrain and carries no
    # grade law), so this family reads it from the feature channel
    bank_seam = _fam("bank_across_seam",
                     _check_bank_across_seam(
                         seam_half_width_m, seam_pins_ll, nodes,
                         open_features.get("bank_foot", [])))
    _pv("BANK FOOT node INSIDE a tile-seam band (owner RULINGS "
        "2026-09-13ah §38 (3): the coverage edge at a seam is a pin line "
        "already at the DEM — 13an, the chain Triangle4XP split 16,298 "
        "times against the tile border)", bank_seam, top_n)
    within = within + bank_seam

    # §34 (10): every ramp ends at the road's TRUE edge; a ramp vertex
    # inside a road ribbon is a lane of carriageway cut away
    ramp_road = _fam("ramp_in_road", _check_ramp_in_road(ways, nodes, ll_to_m))
    _pv("RAMP vertex INSIDE a road ribbon (owner RULINGS 2026-09-14bd "
        "§34 (10): every ramp arriving at a road ends at the road's TRUE "
        "edge — centreline + half width — and the ribbon is never cut)",
        ramp_road, top_n)
    within = within + ramp_road

    # RULINGS 2026-09-29ac (#105): no pavement pair of any class steeper
    # than the road cap — the fallback every unpriced pair answers to
    pav_cap = _fam("pavement_over_road_cap",
                   _check_pavement_over_road_cap(
                       ways, nodes, ll_to_m, late_unknown=_late_unknown,
                       late_floor_m=_late_floor_m, weld_nodes=_weld_nodes,
                       terrace_joints_m=terrace_joints_m))
    _pv("PAVEMENT pair steeper than the ROAD cap (owner RULINGS "
        "2026-09-29ac: the road grade cap is the fallback ceiling of every "
        "pavement class; ring edges + welded neighbours <= 1 m)",
        pav_cap, top_n)
    within = within + pav_cap

    # §33 (6): the cut is the pack object's — plan and depth alike
    obj_off = _fam("object_cut_offset",
                   _check_object_cut_offset(
                       object_cuts_ll, ways,
                       [w for v in open_features.values() for w in v],
                       nodes, ll_to_m))
    _pv("EMITTED cut vertex OUTSIDE its object's WALL LINE (owner RULINGS "
        "2026-09-15e/15g §33 (6): where the pack authored the trench, the "
        "cut's plan is the object's)", obj_off, top_n)
    within = within + obj_off
    obj_dep = _fam("object_cut_depth",
                   _check_object_cut_depth(object_cuts_ll, ways, nodes, ll_to_m))
    _pv("EMITTED cut floor OFF the object's AUTHORED floor plate (§33 (6): "
        "the authored depth overrides mouth_depth_m)", obj_dep, top_n)
    within = within + obj_dep
    # §34 (5) (b): the covered extent of an underpass spans the pavement
    # AND its graded strip, so no ramp vertex stands inside that strip
    ramp_strip = _fam("ramp_in_strip",
                      _check_ramp_in_strip(ways, nodes, ll_to_m, face_holes_m,
                                           object_cuts_ll, portal_cuts_ll))
    _pv("RAMP vertex INSIDE a runway/taxiway GRADED STRIP (RULINGS "
        "2026-09-15h §34 (5) (b): the covered extent of an underpass "
        "beneath a taxiway or runway spans the pavement AND its strip — "
        "the mouth opens beyond the strip and the ramp descends outside "
        "it)", ramp_strip, top_n)
    within = within + ramp_strip

    # §39 (2): every emitted edge — pavement ring AND role-less feature
    # way — against the tile's foreign constrained edges
    _hair_exempt: dict = {}
    hairline = _fam("hairline_pair",
                    _check_hairline_pair(
                        shore_edges_ll, nodes, ways,
                        [w for v in open_features.values() for w in v],
                        proximity_m, wall_lines, exempt=_hair_exempt))
    # RULINGS 2026-12-04l: the same-unit level pairs, counted and printed
    if family_out is not None:
        family_out["_hairline_pair_exempt"] = dict(_hair_exempt)
    if _hair_exempt and not quiet:
        print(f"  ({_hair_exempt.get('base_plane_step', 0)} hairline_pair vertex(es) beside "
              f"another level of their own unit exempt as base_plane_step, RULINGS 2026-12-04l)")
    _pv("EMITTED VERTEX laid BESIDE a foreign constrained edge or vertex, "
        "or an emitted SEGMENT under the identity spacing (owner RULINGS "
        "2026-09-13bk/13bt/13bu §39, ANGLE-FREE: LEMD's bank foot 0.06 mm "
        "from the water line, VMMC's bent chord, KCLT's 2.79 mm water "
        "sliver — 2.30 M / 0.38 M / 1.23 M sliver triangles)",
        hairline, top_n)
    within = within + hairline

    adjacent_edges = _fam("adjacent_ground_tear",
                          _check_adjacent_ground_edges(ways, nodes, ll_to_m))
    _pv("ADJACENT-GROUND graded-strip TEAR (sub-metre near-vertical edge)",
        adjacent_edges, top_n)
    within = within + adjacent_edges

    # spec §34 (4): the step floor IS the cockpit's own visual threshold —
    # one number, read from the law tables, never typed here
    _ck = cockpit_law()
    ag_step_min, ag_cliff = float(_ck["visual_m"]), float(_ck["cliff_grade"])
    ag_steps = _fam(ADJACENT_GROUND_STEP_FAMILY,
                    _check_adjacent_ground_steps(ways, nodes, ll_to_m,
                                                 ag_step_min, ag_cliff,
                                                 declared_walls))
    _pv(f"ADJACENT-GROUND within-face welded STEP (> {ag_step_min:.2f} m at "
        f"> {ag_cliff * 100:.0f} % between welded neighbours of ONE "
        f"adjacent_ground face; spec §34 (4))",
        ag_steps, top_n)
    within = within + ag_steps

    # issue #97 M1: the cut-back strip between a groundside road and the
    # zone / airside face beside it — REPORT-ONLY (Q-97 owns the intent)
    _gc_h, _gc_r = groundside_cutback_frame()
    gs_cut = _fam(GROUNDSIDE_CUTBACK_FAMILY,
                  _check_groundside_cutback(ways, nodes, ll_to_m,
                                            _gc_h, _gc_r))
    _pv(f"GROUNDSIDE CUT-BACK strip terrace (road vertex <-> nearest zone/"
        f"airside vertex within {_gc_h:.2f} m, grade > {_gc_r * 100:.0f} %; "
        f"issue #97 M1, REPORT-ONLY pending Q-97)", gs_cut, top_n)
    within = within + gs_cut

    # spec §41 (2): the zone strip standing on aircraft pavement — an AREA
    # row read in the SOLID frame (the face's sidecar holes applied)
    zone_pav = _fam(ZONE_ON_PAVEMENT_FAMILY,
                    _check_zone_on_pavement(ways, nodes, ll_to_m,
                                            face_holes_m))
    _pv(f"ADJACENT-GROUND zone strip STANDING ON pavement "
        f"(> {ZONE_ON_PAVEMENT_MIN_AREA_M2:g} m2 of a strip over an "
        f"aircraft-pavement face's SOLID; spec §41 (2))",
        zone_pav, top_n)
    within = within + zone_pav

    strip_seam_tears = _fam("strip_seam_tear",
                            _check_strip_seam_tears(
                                vertices, ways, nodes,
                                declared_walls=declared_walls))
    _pv(f"ADJACENT-GROUND strip SEAM tear (cross-shape step, "
        f"> {STRIP_SEAM_TEAR_MIN_STEP_M:.1f}m at "
        f"> {STRIP_SEAM_TEAR_MIN_GRADE * 100:.0f}% within "
        f"{STRIP_SEAM_TEAR_RADIUS_M:.1f}m; "
        f"> {STRIP_SEAM_OPEN_BOUNDARY_FLOOR_M:.0f}m at the OPEN "
        f"graded→DEM boundary — PROVISIONAL, owner 2026-08-01)",
        strip_seam_tears, top_n)
    # §37 (11) (5): THE TEAR IS THE WALL.  Both adjacent-ground families
    # are stamped from the SAME shore reading the ``sea_wall`` family
    # uses, here in ``run_checks`` so the CLI, the census and the pytest
    # fixtures share one code path (the census-wrapper precedent).
    stamp_sea_wall_tears(list(ag_steps) + list(strip_seam_tears),
                         shore_edges_ll, nodes, ll_to_m)
    # #2072: the hard deck's own ground is the cut's step (its bank, its edge)
    n_deck = stamp_deck_ground_tears(list(ag_steps) + list(strip_seam_tears))
    if not quiet:
        print(f"deck ground tears stamped out of scope (#2072, {DECK_GROUND_TEAR_OUT_OF_SCOPE}): "
              f"{n_deck}")

    within = within + strip_seam_tears

    runway_edge_tie = _fam(RUNWAY_EDGE_TIE_FAMILY,
                           _check_runway_edge_tie(ways, nodes, ll_to_m,
                                                  natural_shore_ll,
                                                  road_cap_governs_ll,
                                                  declared_walls))
    _pv("RUNWAY-EDGE TIE: a vertex of ANY role abeam a runway edge inside "
        "the strip's zone-2 half width standing ABOVE the edge foot by more "
        "than the strip transverse bound (RULINGS 2026-09-06p; geometric, "
        "keyed on v2 adjacent_ground:* refs — empty on a v1 patch)",
        runway_edge_tie, top_n)
    within = within + runway_edge_tie

    _tr_stations: list = []
    transverse, n_tr_st, n_tr_rows, n_tr_shapes = _check_transverse_grade(
        ways, nodes, ll_to_m, taxi_axes,
        terrace_joints_m=terrace_joints_m, stations_out=_tr_stations)
    _fam("transverse", transverse)
    _pv("TRANSVERSE (cross-corridor) grade > the role/letter transverse "
        "cap (ICAO Annex 14 §3.9.11)",
        transverse, top_n)
    if n_tr_rows and not quiet:
        print(f"  ({n_tr_st} transect station(s); {n_tr_rows} censused "
              f"crossing(s) over {n_tr_shapes} shape(s) — coverage is "
              f"pavement a taxi centreline crosses, stations "
              f"{_TRANSVERSE_STEP_M:g} m apart are correlated)")
    # ── THE LOCKSTEP LINE (spec section 12 + AMENDMENT A1 section 8c) ──
    # priced HERE, on the emitted ring; bound THERE, on the ring the final
    # projection saw.  ``broken_by_emit`` is the count the amendment
    # exists to take: bound spans the emit-stage repairs moved after the
    # binding.  Printed whenever the patch carries bound spans, and
    # printed as ZERO-BOUND when it does not, because "the solve bound
    # nothing here" is exactly the fact a reader must not have to infer.
    if _tr_stations:
        # PRINTED EVEN UNDER ``quiet`` — the census runs quiet and this is
        # the round's measurement, not chatter (the ``[bake] UNVERIFIED``
        # precedent: a number a report can omit is a number nobody reads).
        _p, _b, _u, _brk, _bw = transverse_bind_report(
            _tr_stations, xsection_spans)
        print(f"  [transverse-bind] priced {_p} / bound {_b} / unbound "
              f"{_u} / broken_by_emit {_brk}"
              + (f" (worst {_bw:.3f} m)" if _brk else "")
              + ("" if xsection_spans else
                 "  — this patch carries NO bound spans (built before the "
                 "law, or O4_TRANSVERSE_HYPER=0)"))
    within = within + transverse

    spine_dams, n_spine_checked, n_spine_short = (
        _check_drainage_spine_below_pavement(
            open_features.get("gap_drainage_spine", []),
            ways, nodes, ll_to_m))
    _fam("drainage_spine", spine_dams)
    _pv("DRAINAGE SPINE at or above its LOWER adjacent pavement (owner "
        "field report 2026-08-02 — cap 0)", spine_dams, top_n)
    if n_spine_checked and not quiet:
        print(f"  ({n_spine_checked} spine vertex/vertices checked; "
              f"{n_spine_short} below the lower edge by less than the "
              f"PROVISIONAL {_DRAINAGE_SPINE_MIN_FALL_M:.2f} m fall — "
              f"reported, not failed)")
    within = within + spine_dams

    lattice_rows, n_lat_checked, n_lat_unmatched = (
        _check_apron_lattice_membrane(
            apron_lattice_edges_ll,
            # ONE MEMBRANE, ONE JOIN POPULATION (round 3 §1/§3): the
            # sidecar's ``apron_lattice_edges`` now carries the SPINE
            # STATION pairs too, and a station's value lives on an
            # ``apron_spine_station`` way — a lattice-only population
            # would fail to match those endpoints and report every one
            # of them as a LOST measurement.
            list(open_features.get("apron_lattice", []))
            + list(open_features.get("apron_spine_station", [])),
            ways, nodes, ll_to_m))
    _fam("apron_lattice_membrane", lattice_rows)
    _pv("APRON LATTICE MEMBRANE pair over the budget the SOLVE priced it "
        "at (spec heca-apron-round2 Amendment 1 section 1b)",
        lattice_rows, top_n)
    if not quiet and (n_lat_checked or n_lat_unmatched):
        print(f"  ({n_lat_checked} published lattice edge(s) checked"
              + (f"; {n_lat_unmatched} SKIPPED — an endpoint is not an "
                 f"emitted node, so the pair is a LOST MEASUREMENT, not "
                 f"a pass" if n_lat_unmatched else "") + ")")
    within = within + lattice_rows

    # ── THE AIRSIDE NO-STEP LAW (owner ruling RULINGS 2026-08-27) ────
    no_step_rows, n_ns_checked, n_ns_unmatched = _check_airside_no_step(
        airside_no_step_edges_ll,
        # The membrane's own emitted breaklines carry the values of every
        # interior endpoint; a ring-only population would report each of
        # them as a LOST measurement (the round-3 lattice/station
        # precedent, same reason).
        # (#2356: and a walled cut's rim -- a node only the rim carries is the
        # rim's, not the floor's on the other side of the wall)
        [w for cls in _NO_STEP_POLYLINE_FEATURES
         for w in open_features.get(cls, [])]
        + _fam_wall_face.walled_rims(wall_lines, nodes, _rims),
        ways, nodes, ll_to_m, weld_nodes=_weld_nodes)
    no_step_rate_rows, n_ns_st, n_ns_ways = _check_airside_no_step_rate(
        ways,
        [w for cls in _NO_STEP_POLYLINE_FEATURES
         for w in open_features.get(cls, [])],
        nodes, ll_to_m, terrace_joints_m=terrace_joints_m)
    # (#2356: the step across a walled drop is the wall's own)
    _across = _fam_wall_face.across_wall(wall_lines, ll_to_m)
    no_step_rows = [r for r in no_step_rows if not _across(r.pt_a, r.pt_b)]
    no_step_all = no_step_rows + no_step_rate_rows
    _fam("airside_no_step", no_step_all)
    _pv("AIRSIDE NO-STEP: a pair over cap x DIRECT distance, or a "
        "membrane station whose grade CHANGE outruns the aerodrome's "
        "vertical-curve rate (owner ruling RULINGS 2026-08-27 — no step "
        "in airside pavement is lawful; relief spread smoothly is)",
        no_step_all, top_n)
    if not quiet and (n_ns_checked or n_ns_unmatched or n_ns_st):
        print(f"  ({len(no_step_rows)} direct-distance row(s) over "
              f"{n_ns_checked} published edge(s)"
              + (f"; {n_ns_unmatched} SKIPPED — an endpoint is not an "
                 f"emitted node, so the pair is a LOST MEASUREMENT, not "
                 f"a pass" if n_ns_unmatched else "")
              + f"; {len(no_step_rate_rows)} rate row(s) over {n_ns_st} "
                f"membrane station(s) on {n_ns_ways} polyline(s) — the "
                f"rate reader's blind spot is the strip family's own, "
                f"derived per row at its OWN spacing)")
    within = within + no_step_all

    lateral, n_lat_stations, n_lat_shapes = _check_lateral_contiguity(
        ways, nodes, ll_to_m, station_caps_ll=station_caps_ll)
    _fam("lateral_contiguity", lateral)
    _pv("LATERAL CONTIGUITY: road graded looser than the STRICTEST class in "
        "its laterally-contiguous cross-section (owner FINAL 2026-08-02)",
        lateral, top_n)
    if n_lat_stations and not quiet:
        print(f"  ({n_lat_stations} road station(s) censused; "
              f"{n_lat_shapes} road shape(s) flagged — stations "
              f"{_LATERAL_STEP_M:g} m apart on one shape are correlated)")
    within = within + lateral

    strip_long, n_sl_pairs, n_sl_ways = _check_strip_longitudinal_grade(
        ways, nodes, ll_to_m, natural_shore_ll)
    _fam("strip_longitudinal", strip_long)
    _pv("STRIP ABEAM-LONGITUDINAL grade > the by-code strip cap (ICAO "
        "Annex 14 §3.4.13 / FAA AC 150/5300-13B §3.16.5 item 1 — "
        "standing law)",
        strip_long, top_n)
    if n_sl_pairs and not quiet:
        print(f"  ({n_sl_pairs} along-axis strip pair(s) censused over "
              f"{n_sl_ways} band(s))")
    within = within + strip_long

    # ── §A3(b) — the strip's CURVATURE law ───────────────────────────
    strip_arc, n_sa_st, n_sa_ways = _check_strip_arc_rate(
        ways, nodes, ll_to_m, natural_shore_ll)
    _fam("strip_arc", strip_arc)
    _pv("STRIP LONGITUDINAL grade-CHANGE rate > the strip arc law "
        "(FAA AC §3.16.5 item 5 ±2%/30.5 m; ICAO §3.4.14 is qualitative "
        "— PROVISIONAL operationalization, owner question 2)",
        strip_arc, top_n)
    if n_sa_st and not quiet:
        print(f"  ({n_sa_st} strip station(s) censused over {n_sa_ways} "
              f"band(s); rate-reader blind spot is derived per row at its "
              f"OWN station spacing — q·(1/dp + 1/dn), see "
              f"_rate_reader_blind_spot — and rows inside it are "
              f"PASS-with-residual)")
    within = within + strip_arc

    # ── §A1 — the END-corridor TRANSVERSE law ────────────────────────
    resa_tr, n_rt_pairs, n_rt_ways = _check_resa_transverse_grade(
        ways, nodes, ll_to_m, road_cap_governs_ll, end_profile_yields_ll,
        natural_shore_ll)
    _fam("resa_transverse", resa_tr)
    _pv("RESA / END-CORRIDOR TRANSVERSE grade > the per-authority cap "
        "(FAA Table 3-6 S-3 inside 61 m, Fig 3-35 ±5% beyond; ICAO "
        "Annex 14 §3.5.11 ±5%)",
        resa_tr, top_n)
    if n_rt_pairs and not quiet:
        print(f"  ({n_rt_pairs} across-corridor pair(s) censused over "
              f"{n_rt_ways} band(s))")
    within = within + resa_tr

    # ── §A4 — the RADIO ALTIMETER OPERATING AREA ─────────────────────
    raoa, n_ra_st, n_ra_ways = _check_raoa_rate(ways, nodes, ll_to_m,
                                                end_profile_yields_ll)
    _fam("raoa", raoa)
    _pv("RAOA grade-change rate > 2%/30 m (ICAO Annex 14 §3.8.4; no FAA "
        "equivalent exists — a no-op under the FAA ruleset)",
        raoa, top_n)
    if n_ra_st and not quiet:
        print(f"  ({n_ra_st} pre-threshold station(s) censused over "
              f"{n_ra_ways} band(s))")
    within = within + raoa

    # ── §B3 — the DRAINAGE MINIMUM ───────────────────────────────────
    drain_min, n_dm_pairs, n_dm_ways = _check_drainage_minimum(
        ways, nodes, ll_to_m)
    _fam("drainage_minimum", drain_min)
    _pv("SURFACE FLATTER than its drainage minimum (FAA AC §5.9.1.1 "
        "0.5% apron — ICAO states no apron minimum, so this family is a "
        "no-op there; the groundside/road half RETIRED, owner 2026-08-14)",
        drain_min, top_n)
    if n_dm_pairs and not quiet:
        print(f"  ({n_dm_pairs} drainage pair(s) censused over "
              f"{n_dm_ways} surface(s))")
    within = within + drain_min

    # ── THE RUNWAY CROWN — the drainage law the 2026-08-14 scope KEPT ──
    crown_short, n_cr_nodes, n_cr_no_ridge, n_cr_undeclared = (
        _check_runway_crown(ways, nodes, ll_to_m, crown_by_nid,
                            open_features.get("crown_spine", [])))
    _fam("runway_crown", crown_short)
    _pv("RUNWAY CROWN below its DECLARED drop (ICAO Annex 14 §3.1.19 / "
        "FAA Table 3-6 S-1 1% transverse minimum, BOUND on runways by "
        "owner d48bc0a; the per-node declared field is the sidecar's "
        "crown_drops — rows at a runway/taxiway INTERSECTION carry the "
        "cited exception and are adjudicated out of scope)",
        crown_short, top_n)
    if (n_cr_nodes or n_cr_no_ridge or n_cr_undeclared) and not quiet:
        print(f"  ({n_cr_nodes} crowned runway node(s) censused against "
              f"the ridge breakline"
              + (f"; {n_cr_undeclared} runway shape(s) declared NO crown "
                 f"and were judged against the ruleset floor"
                 if n_cr_undeclared else "")
              + (f"; {n_cr_no_ridge} node(s) had NO crown-spine ridge in "
                 f"the patch at all" if n_cr_no_ridge else "")
              + ")")
    within = within + crown_short

    wall_in_strip = _fam(
        "wall_in_runway_strip",
        _check_no_wall_in_runway_strip(ways, nodes, ll_to_m, portal_cuts_ll))
    _pv("RETAINING WALL inside a RUNWAY STRIP footprint (owner ruling "
        "2026-08-01: walls are never lawful at a runway edge — cap 0)",
        wall_in_strip, top_n)
    within = within + wall_in_strip

    channel_floor = _fam(
        "channel_floor_at_declaration",
        _check_channel_floor_at_declaration(ways, nodes, channel_declared,
                                            _channel_ramps_declared(channel_facilities)))
    _pv("CHANNEL FLOOR off its own declared profile (§45 (3): the pack's "
        "floor plate, a credible lidar inset's DTM floor, or the deck top "
        "less bridge.clearance_m — whichever the record declares)",
        channel_floor, top_n)
    within = within + channel_floor
    channel_crest = _fam(
        "channel_crest_at_edge",
        _check_channel_crest_at_edge(ways, nodes, channel_declared, proximity_m,
                                     _channel_ledge_pins(channel_facilities)))
    _pv("CHANNEL CREST off the governed cell it edges (§45 (5): crest = "
        "\"design\" — the SOLVED surface at the corridor edge, never DEM)",
        channel_crest, top_n)
    within = within + channel_crest

    stacked = _fam("stacked_nodes", _check_stacked_nodes(vertices, ways))
    _pv("STACKED NODES (distinct node ids at one coordinate, values "
        "disagree — owner invariant 2026-07-19, cap 0)",
        stacked, top_n)
    within = within + stacked

    sentinel = _fam("sentinel_elevation",
                    _check_sentinel_elevation(ways, nodes, ground_envelope))
    _pv(f"SENTINEL ELEVATION (emitted vertex more than {sentinel_drop_m():g} m "
        f"outside the ground band — the sidecar's ground envelope, else the "
        f"patch's own {SENTINEL_FLOOR_PCTL:g}th..{100 - SENTINEL_FLOOR_PCTL:g}th "
        f"percentiles — RULINGS 2026-09-13 / issue #623, cap 0)", sentinel, top_n)
    within = within + sentinel

    _cross_exempt: dict = {}
    cross = _fam("cross_shape", [r for r in _check_cross_shape_proximity(
        vertices, ways, proximity_m, max_grade,
        terrace_joints_m=terrace_joints_m, basin_declared=basin_declared,
        late_unknown=_late_unknown, late_floor_m=_late_floor_m,
        weld_nodes=_weld_nodes, exempt=_cross_exempt) if not _across(r.pt_a, r.pt_b)])
    # RULINGS 2026-12-04j: the same-unit level pairs, counted and printed
    if family_out is not None:
        family_out["_cross_shape_exempt"] = dict(_cross_exempt)
    if _cross_exempt and not quiet:
        print(f"  ({_cross_exempt.get('base_plane_step', 0)} cross_shape row(s) between "
              f"levels of one unit exempt as base_plane_step, RULINGS 2026-12-04j)")
    _pv(f"CROSS-SHAPE proximity (≤ {proximity_m}m) "
        f"grade > {max_grade_pct}%",
        cross, top_n)

    # NEAR-MISS BUILDING FRONTAGE — the solve's frontage law edges, judged on
    # the emitted patch.  A separate family from ``cross_shape`` because it is
    # a different law with a different scope: cross-shape proximity is capped
    # at SHARED_VERTEX_TOL_M (0.5 m) and reads 0 everywhere, while this binds
    # out to BUILDING_FRONTAGE_NEAR_MISS_M against the pad's own node.
    near_miss = _fam("frontage_near_miss",
                     _check_frontage_near_miss(
                         ways, nodes, ll_to_m, apron_tier=apron_tier,
                         face_holes_m=face_holes_m,
                         feature_ways=[w for v in open_features.values()
                                       for w in v],
                         terrace_joints_m=terrace_joints_m))
    _pv(f"NEAR-MISS BUILDING FRONTAGE (soft pavement within "
        f"{_BUILDING_FRONTAGE_NEAR_MISS_M:g} m of a pad, across the sliver, "
        f"vs the pad's own node at the apron cap)",
        near_miss, top_n)
    cross = cross + near_miss

    def _not_across(got):
        return [r for r in got if not _across(r.vert_pt, r.proj_pt)]
    steps = _fam("vertex_to_edge_step", _not_across(_check_vertex_to_edge_step(
        vertices, edges, ways, edge_search_m, edge_step_m,
        terrace_joints_m=terrace_joints_m,
        basin_declared=basin_declared)))
    mid_steps = _fam("mid_edge_step", _not_across(_check_edge_midpoint_step(
        edges, ways, edge_search_m, edge_step_m,
        terrace_joints_m=terrace_joints_m,
        basin_declared=basin_declared)))
    # The step split went with the rest of the break machinery (§2): a
    # step near a solver-declared break node used to be dropped from both
    # step checks (at a 2.0 m tolerance, wider than the vertex-pair
    # split's weld tolerance).  Full census now.
    _ps(f"VERTEX-TO-EDGE step (within {edge_search_m}m of "
        f"another shape)",
        steps, top_n, edge_step_m)

    _ps(f"MID-EDGE step (sample along each edge, compare to "
        f"nearest other-shape edge)",
        mid_steps, top_n, edge_step_m)

    # §40 (5) (4) ``runway_step``: THE SAME TWO READERS, restricted to
    # RUNWAY-FAMILY pairs and run at the runway's own floor
    # (``emit.materiality.runway_step_m``, 0.10 m) instead of the
    # cockpit's general 0.5 m VISUAL threshold — ``pair_ok`` and
    # ``edge_step_m`` are the two options these readers already carry, so
    # no third step reader is written (owner RULINGS `7e90032`).
    #
    # THE TWO INSTRUMENTS AGREE EXACTLY.  v2's ``verify.runway.runway_
    # step`` states the ruling's own allowance, ``max(runway_step_m,
    # runway_transverse_cap x d)``; a step row exists only within the
    # CONTACT TOLERANCE (1.0 m, ``_STEP_CONTACT_TOL_M`` =
    # ``instrument.step_contact_tol_m``), where the cap term is at most
    # 0.025 x 1.0 = 0.025 m — always under the 0.10 m floor — so the
    # floor governs every row on both sides and this flat reading is the
    # same number.  ``tests/test_harness.py`` twins it.
    def _rw_pair(wa, wb) -> bool:
        return (effective_role(wa) in MATERIALITY_RUNWAY_FAMILY_ROLES
                and effective_role(wb) in MATERIALITY_RUNWAY_FAMILY_ROLES)

    _rw_step_m = _RUNWAY_STEP_M
    rw_steps = _fam("runway_step",
                    _check_vertex_to_edge_step(
                        vertices, edges, ways, edge_search_m, _rw_step_m,
                        pair_ok=_rw_pair,
                        terrace_joints_m=terrace_joints_m,
                        basin_declared=basin_declared)
                    + _check_edge_midpoint_step(
                        edges, ways, edge_search_m, _rw_step_m,
                        pair_ok=_rw_pair,
                        terrace_joints_m=terrace_joints_m,
                        basin_declared=basin_declared))
    _ps(f"RUNWAY STEP (two faces of the runway family, floor "
        f"{_rw_step_m:g} m — §40 (5) (4))", rw_steps, top_n, _rw_step_m)

    # ── THE ONE ROW SITE WRITER (issues #106 / #107) ─────────────────
    # Attach a geographic location (lat, lon) to each finding so callers
    # can point a user at the spot in their apt.dat / DSF.
    #
    # THE DEFECT THIS CLOSES.  Every reader works in the census's METRE
    # frame and already carries the row's endpoints there (``row_points``
    # — the ``site_m`` of the row dump).  Most readers project them back
    # themselves (``_rate_row_site``, ``_check_within_shape``); the ones
    # that do not used to fall through to the CENTROID OF THE RING the row
    # was found on.  Measured on ``nlwfroad100c_NLWF``: a 2.72 m
    # ``adjacent_ground_step`` row whose ``site_m`` is
    # ``[[645.34, 12.36], [645.33, 13.94]]`` printed
    # ``-14.3115574, -178.0666656`` — the layout origin's neighbourhood,
    # no patch vertex within 6 m, 645 m west of the real pair (nodes -346
    # / -347).  That is the same class of wrong answer RULINGS 2026-09-12aj
    # (a) ruled on for the rate readers, reached by the other door.
    #
    # So the fallback is no longer the ring: it is the row's OWN site_m,
    # carried through the SAME inverse projection every other family uses
    # (``_rate_row_site`` — the pair MIDPOINT, the convention R19-5 and
    # 12aj (a) both set).  A per-family transform would be a second copy
    # of that projection, which is the census-wrapper defect.  The ring
    # centroid survives only for a row that carries no endpoints at all.
    def _way_latlon(way):
        lls = [nodes[n] for n in (getattr(way, "nids", None) or [])
               if n in nodes]
        if not lls:
            return (None, None)
        return (sum(p[0] for p in lls) / len(lls),
                sum(p[1] for p in lls) / len(lls))

    def _stamp_row_sites(rows) -> None:
        for r in rows:
            # A row that already KNOWS where it is keeps its own site.
            if getattr(r, "lat", None) is not None:
                continue
            lat = lon = None
            a, b = row_points(r)
            if a is not None and b is not None:
                lat, lon = _rate_row_site(ll_to_m, a, b)
            if lat is None:
                lat, lon = _way_latlon(getattr(r, "way_a", None)
                                       or getattr(r, "way_v", None))
            r.lat, r.lon = lat, lon

    _stamp_row_sites(within + cross)
    # The step rows used to be stamped UNCONDITIONALLY from their ring, so
    # a step family that knew its site had it overwritten.  None does
    # today; the guard makes that a contract rather than a coincidence.
    _stamp_row_sites(steps + mid_steps + rw_steps)

    # ── THE FACES ON EACH SIDE OF EVERY PAIR (owner RULINGS 2026-09-12aj
    # (c)) ────────────────────────────────────────────────────────────
    # A within-shape pair is walked on ONE ring, so ``way_a is way_b`` and
    # ``row_roles`` reported that ring twice.  LEMD's 81 % rise — the T4S
    # pad rim 1.22 m over the apron 1.5 m away, in front of four heavy
    # stands — therefore read ``building|building``, the cockpit block's
    # rolled-on test said "landside, visual only", and the sharpest
    # reading of a real wall bucketed REPORT.
    #
    # The vertex is SHARED, and the law already answers who owns a shared
    # value: the SENIOR face (``precedence.toml`` authority order, the
    # same rank ``_authority_rank`` reads).  Every node is indexed to the
    # senior role of the faces carrying it, ONCE, and every row's two
    # endpoints are stamped from that index.  The join is by EXACT
    # coordinate in the census's own metre frame at millimetre
    # quantisation — the ``stamp_relaxed_rows`` idiom, an identity join on
    # emitted coordinates, never a proximity match.
    def _vkey(x: float, y: float) -> Tuple[int, int]:
        return (int(round(float(x) * 1000.0)), int(round(float(y) * 1000.0)))

    _senior_at: Dict[Tuple[int, int], str] = {}
    for _w in ways:
        _role = effective_role(_w)
        if not _role:
            continue
        _rank = _authority_rank(_role)
        for _nid in _w.nids:
            if _nid not in nodes:
                continue
            _k = _vkey(*ll_to_m(*nodes[_nid]))
            _cur = _senior_at.get(_k)
            if _cur is None or _rank < _authority_rank(_cur):
                _senior_at[_k] = _role
    if _senior_at:
        for _row, _pa, _pb in (
                [(v, v.pt_a, v.pt_b) for v in within + cross]
                + [(q, q.vert_pt, q.proj_pt) for q in steps + mid_steps + rw_steps]):
            for _pt, _attr in ((_pa, "role_a"), (_pb, "role_b")):
                if _pt is None:
                    continue
                # a published-edge family carries lat/lon endpoints and a
                # ring family metres: try the metre reading first, then
                # the projected one — a metre pair read as lat/lon lands
                # nowhere and simply misses, which is the safe direction
                # (the row keeps its way-based roles).
                for _cand in (_pt, ll_to_m(float(_pt[0]), float(_pt[1]))):
                    _hit = _senior_at.get(_vkey(*_cand))
                    if _hit is not None:
                        setattr(_row, _attr, _hit)
                        break

    # ── OUT OF SCOPE: the TRULY DISCONNECTED groundside rings ──────────
    # RULINGS 2026-08-06 ("ONE graph"), binding point 3: geometry with no
    # route, frontage or weld coupling to the solved network is NOT
    # SOLVED — it stays at its DEM seed by construction and mints
    # nothing.  The rings are the SOLVE's own answer, carried in the
    # ``disconnected_rings`` sidecar key; nothing is re-derived here, so
    # the coupling law and the census cannot drift apart (the second
    # predicate is exactly what the frontage-gap lesson cost).
    #
    # MARKED, NEVER DROPPED.  The row stays in every family count and in
    # the worst-row lists; ``adjudication`` carries it under its own
    # heading, the same treatment the version-deferred family gets.
    if disconnected_rings_m:
        _mark_disconnected(within + cross, steps + mid_steps + rw_steps,
                           disconnected_rings_m)

    # ── OUT OF SCOPE: THE LAST RESORT's RELAXED ROWS (04x-2) ─────────
    if relaxed_rows:
        n_relaxed_stamped = stamp_relaxed_rows(within + cross, relaxed_rows, ll_to_m)
        if not quiet:
            print(f"  ({len(relaxed_rows)} relaxed row(s) in the sidecar [04t(1)]; "
                  f"{n_relaxed_stamped} census row(s) hold at their relaxed cap "
                  f"and are reported under {RELAXED_OUT_OF_SCOPE!r})")
    # ── OUT OF SCOPE: THE YIELDING FAMILIES' ROWS (RULINGS 2026-09-08d) ──
    if yielded_rows:
        n_yielded_stamped = stamp_relaxed_rows(within + cross, yielded_rows, ll_to_m,
                                               tag=YIELDED_OUT_OF_SCOPE)
        if not quiet:
            print(f"  ({len(yielded_rows)} yielded row(s) in the sidecar [08d]; "
                  f"{n_yielded_stamped} census row(s) hold at their built grade "
                  f"and are reported under {YIELDED_OUT_OF_SCOPE!r})")

    # ── OUT OF SCOPE: ONE GEOMETRY, ONE ROW SET ───────────────────────
    # Lead ruling 2026-08-07 ("Role-less feature ways side with their
    # host"): where an articulation way's geometry duplicates a host way's,
    # the rows belong to the HOST ONLY.  The host's own way carries the
    # same vertices and is judged by the same law at the same cap, so a row
    # minted on the articulation way alone is the SECOND reading of one
    # geometry.  MARKED, NEVER DROPPED — it stays in its family count and
    # in every worst-row list, and ``adjudication`` carries it under its own
    # heading, exactly as the disconnected rings above.
    if _feature_hosts:
        for _r in within + cross + steps + mid_steps + rw_steps:
            if _r.out_of_scope is None and role_less_host_duplicate(_r):
                _r.out_of_scope = "role_less_host_duplicate"

    # BACK TO THE CENSUS FRAME (#772), last: every stamp and join above
    # ran in the metric every family read in.
    _rows_to_census_frame(
        [within, cross, steps, mid_steps, rw_steps,
         *((family_out or {}).values())], _to_census)
    return within, cross, steps + mid_steps + rw_steps


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("osm", type=Path,
                   help="Path to an X-Plane patch.osm file.")
    p.add_argument("--max-grade", type=float, default=1.5,
                   help="Max permitted grade in %% (default 1.5)")
    p.add_argument("--proximity-m", type=float, default=SHARED_VERTEX_TOL_M,
                   help="Cross-shape proximity radius (defaults to the solver's "
                        "SHARED_VERTEX_TOL_M weld tolerance — vertices farther "
                        "apart are independent solver nodes, not a grade pair)")
    p.add_argument("--edge-search-m", type=float, default=5.0,
                   help="Vertex-to-edge search radius (default 5.0 m)")
    p.add_argument("--edge-step-m", type=float, default=0.5,
                   help="Max permitted vertex-to-edge step in m "
                        "(default 0.5)")
    p.add_argument("--top-n", type=int, default=10,
                   help="Show this many worst violations per check")
    p.add_argument("--strict", action="store_true",
                   help="Exit 1 if any check has any violation.")
    args = p.parse_args(argv)
    # AXES SIDECAR (2026-07-02): ``layout.to_osm`` writes the taxi axes +
    # chained routes to ``<patch>.axes.json`` so the STANDALONE check can
    # apply the SAME within-shape law the solver and the suite use (spine
    # membership, per-letter caps, anisotropic Δs∥ credit).  Auto-loaded
    # when present; without it the check is context-free and over-flags
    # every spine/blend-relaxed pair.
    #
    # ONE READER: ``law_context_from_sidecar`` (above) is the only place a
    # sidecar key is turned into a law keyword.  This CLI, the harness
    # census and the test fixtures all go through it, so a new key is
    # wired in exactly once (both historical frame errors — a lane wrapper
    # that dropped ``terrace_joints`` and one that dropped ``ruleset`` —
    # came from a second, hand-written copy of this block).
    try:
        ctx = law_context_from_sidecar(args.osm, announce=True)
    except FileNotFoundError:
        print("  (no axes sidecar — CONTEXT-FREE check.  These counts "
              "OVERCOUNT by construction and are not defect counts; see "
              "CLAUDE.md 'The standard test harness'.)")  # noqa: F541
        ctx = {}
    except Exception as ex:
        print(f"  (axes sidecar unreadable, context-free check: {ex})")
        ctx = {}
    # THE COCKPIT BLOCK IS PRINTED FIRST (§31 (6)) — and from the SAME
    # run: ``run_checks`` reports as it goes, so its output is captured and
    # replayed under the block rather than the checks being run twice.  One
    # code path with the harness census: the same ``family_out``, the same
    # ``cockpit_block`` / ``cockpit_block_lines``.
    import io as _io
    import contextlib as _ctx
    families: dict = {}
    _buf = _io.StringIO()
    with _ctx.redirect_stdout(_buf):
        within, cross, steps = run_checks(
            args.osm,
            max_grade_pct=args.max_grade,
            proximity_m=args.proximity_m,
            edge_search_m=args.edge_search_m,
            edge_step_m=args.edge_step_m,
            top_n=args.top_n,
            family_out=families,
            **ctx,
        )
    try:
        for line in cockpit_block_lines(cockpit_block(families)):
            print(line)
    except Exception as ex:                                # pragma: no cover
        print(f"  (COCKPIT block unavailable: {ex})")
    print(_buf.getvalue(), end="")
    if args.strict and (within or cross or steps):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
