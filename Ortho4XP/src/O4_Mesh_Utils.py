import time
import sys
import os
import pickle
import subprocess
import numpy
import math
from math import cos, pi
import O4_Console_Encoding as CONSOLE
import O4_DEM_Utils as DEM
import O4_Airport_Elevation_Insets as INSETS
import O4_Elevation_Level as ELEVATION_LEVEL
import O4_Curv_Data_Posting as DATA_POSTING
import O4_Object_Stage_Beside as OBJECT_STAGE_BESIDE
import O4_UI_Utils as UI
import O4_File_Names as FNAMES
import O4_Rebuild_Cache as REBUILD
import O4_Text_Files as TEXT
import O4_Geo_Utils as GEO
import O4_Lidar_Shoreline as LIDAR_SHORE
import O4_Rock_Mesh as ROCK_MESH
import O4_Mesh_IO as MESH_IO
import O4_Road_Bank as ROAD_BANK
import O4_Mesh_Pins as MESH_PINS
import O4_Patch_Voids as PATCH_VOIDS
import O4_Triangle_IO as TRI_IO
import O4_Triangle_Binary as TRI_BIN
import O4_Step_Overlap as OVERLAP
import O4_Proj_Runtime as PROJRT
import O4_Sea_Leak_Guard as SEA_LEAK
import O4_Vector_Utils as VECT
import O4_OSM_Utils as OSM
import O4_Version
from O4_Bank_Annulus import (BANK_RINGS_STATS, _bank_rings_from_patches,
                              bank_annulus_polygon, patch_paths_read)

if "dar" in sys.platform:
    Triangle4XP_cmd = os.path.join(FNAMES.Utils_dir, "mac", "Triangle4XP ")
    sort_mesh_cmd = os.path.join(FNAMES.Utils_dir, "mac", "moulinette ")
    unzip_cmd = os.path.join(FNAMES.Utils_dir, "mac", "7zz")
    if not os.path.exists(unzip_cmd):
        unzip_cmd = "7z"
elif "win" in sys.platform:
    Triangle4XP_cmd = os.path.join(FNAMES.Utils_dir, "win", "Triangle4XP.exe ")
    sort_mesh_cmd = os.path.join(FNAMES.Utils_dir, "win", "moulinette.exe ")
    unzip_cmd = os.path.join(FNAMES.Utils_dir, "win", "7z.exe")
else:
    Triangle4XP_cmd = os.path.join(FNAMES.Utils_dir, "lin", "Triangle4XP ")
    sort_mesh_cmd = os.path.join(FNAMES.Utils_dir, "lin", "moulinette ")
    unzip_cmd = "7z "


community_server = False
if os.path.exists(FNAMES.resource_path("community_server.txt")):
    try:
        with TEXT.open_supplied(
                FNAMES.resource_path("community_server.txt")) as f:
            lines = f.readlines()
        for line in lines:
            line = line.strip()
            if not line:
                continue
            if "#" in line:
                if line[0] == "#":
                    continue
                else:
                    line = line.split("#")[0].strip()
            if not line:
                continue
            community_server = True
            community_prefix = line
            break
    except:
        pass


##############################################################################


##############################################################################
####################################################################################
# §39 (3) THE MESH PRE-FLIGHT — THE HAIRLINE (owner RULINGS 2026-09-13an,
# 13bk; spec design-surface-spec §39).
#
# TWO SIGHTINGS OF ONE CLASS, both of them a constrained edge laid within
# millimetres of, and parallel to, another:
#
#  * SPLP (13an): a ``PATCH_RING_MARKER`` bank-foot segment 0.0237 m east
#    of and exactly parallel to the TILE BORDER.  Triangle4XP's ``-Y``
#    forbids Steiner points on the OUTER boundary but not on interior
#    segments, so every candidate on the bank segment encroaches the
#    border 2.37 cm away and Triangle split the BANK segment instead —
#    16,298 times over 1.92 m, 23,994 triangles under 1e-5 m^2: the
#    texture tear.
#  * LEMD (13bk): the same bank foot 0.0594-0.2644 mm from the OSM water
#    edge over 25-131 m, at 0.000 deg.  2,301,676 triangles under 0.1 m^2,
#    73 % of the tile, DSF 22.0 -> 28.5 MB, and X-Plane would not load it.
#
# THE READING is the pair's SLENDERNESS: how many times Triangle must
# split the shorter segment to fill the wedge, which is its length over
# the gap.  LEMD's worst pair reads 24.83 m / 0.0000594 m = 418,000;
# SPLP's reads only 224 and is caught by the boundary clause instead
# (``-Y`` means the wedge cannot be relieved at all there, at any
# slenderness).  A pair 0.12-0.50 m apart is ordinary layout — LEMD's own
# patch carries 367 of those between neighbouring rings — and is
# REPORTED, never refused: the law here is what the MESHER cannot build,
# not what the design surface may place.
#
# ``O4_HAIRLINE_PREFLIGHT=report`` downgrades the refusal to a warning
# (this round's experiment knob, removed once the owner has adjudicated
# the tiles it fires on); ``=off`` skips the audit entirely.
####################################################################################

#: THE PARALLEL GATE IS WITHDRAWN (owner RULINGS 2026-09-13bu): KCLT's two
#: cascades stand at 29.08 and 89.20 deg — the catching predicate is
#: angle-free.  The constant stays only so an old caller fails loudly.
HAIRLINE_PARALLEL_DEG = None
#: A node pair, a constrained segment or a bent chord CLOSER than this is
#: unmeshable whatever its neighbourhood — KCLT 13bu's own bar
#: ("constrained segments under 10 mm 28 -> 0"), which also catches VMMC's
#: 0.0124-0.0497 mm triples and leaves the centimetre-scale OSM segments
#: every real tile carries.  An assumption, named as one.
#: The identity spacing the law is written against — ``auto_patch_v2``'s
#: ``emit.identity.min_distinct_spacing_m``, read from the law tables when
#: they are importable and this constant otherwise (the mesh runs with no
#: v2 law object in hand).
#: (both live in ``O4_Hairline`` so light callers skip the mesh.)
from O4_Hairline import HAIRLINE_DEGENERATE_M, HAIRLINE_SPACING_M  # noqa: E402

#: REFUSE a non-boundary pair whose shorter segment is at least this many
#: times its own gap: the Steiner cascade Triangle would have to build.
#: An ASSUMPTION calibrated on the two measured sightings, never a law —
#: two runs quoted at two thresholds are not comparable.  LEMD's nine
#: patch/water pairs read 95,714-417,901; its 367 ordinary ring-vs-ring
#: neighbours 0.12-0.50 m apart read under 500.
HAIRLINE_SLENDERNESS = 1.0e4
#: REFUSE a pair against the OUTER BOUNDARY under this gap, whatever its
#: slenderness: ``-Y`` forbids Steiner points there, so the wedge can only
#: be relieved by splitting the OTHER segment, and Triangle's encroachment
#: rule makes that cascade geometric (SPLP 13an: a 5.32 m bank segment
#: 0.0237 m from the meridian, split 16,298 times).  Also an assumption:
#: it separates SPLP's 23.7 mm from the harmless 444 mm land segments
#: every tile carries beside its border.
HAIRLINE_BOUNDARY_GAP_M = 0.1
#: §39 (2) as amended here: a vertex CLOSER than this to a constrained edge
#: is ON it, not beside it — the emitted identity is 11 decimal places of a
#: degree, so a point that lies exactly on a line is written up to half a
#: quantum off (0.6 um).  A coincident vertex is what the mesher SPLITS the
#: segment at, cleanly; there is no wedge to fill.  ``check_grade``'s
#: ``HAIRLINE_ON_EDGE_M`` is the same number on the patch side.  It hides
#: none of the four measured sites: the nearest, VMMC, is 0.0124 mm — 5,600
#: times this.
HAIRLINE_ON_EDGE_M = 2.0 * 111_320.0 * 1.0e-11


def _hairline_read_poly(poly_file):
    """``(nodes, segments)`` of a Triangle ``.poly`` and its ``.node``.

    Both are read in the ``.poly``'s own TILE-RELATIVE DEGREE frame, which
    is the frame Triangle triangulates in — reading the pair in metres
    through a projection is the very mistake §39 exists to catch.
    """
    node_file = poly_file[:-5] + ".node" if poly_file.endswith(".poly") \
        else poly_file + ".node"

    def toks(handle):
        for line in handle:
            parts = line.split()
            if parts and not parts[0].startswith("#"):
                yield parts

    nodes = {}
    with open(node_file) as handle:
        gen = toks(handle)
        count = int(next(gen)[0])
        for _ in range(count):
            parts = next(gen)
            nodes[int(parts[0])] = (float(parts[1]), float(parts[2]))
    segments = []
    with open(poly_file) as handle:
        gen = toks(handle)
        next(gen)                                    # the ``.node`` reference
        count = int(next(gen)[0])
        for _ in range(count):
            parts = next(gen)
            segments.append((int(parts[1]), int(parts[2]),
                             int(parts[3]) if len(parts) > 3 else 0))
    return nodes, segments


def hairline_findings(poly_file, lat, *, spacing_m=HAIRLINE_SPACING_M):
    """§39 (2)/(3) as AMENDED (owner RULINGS 2026-09-13bt / 13bu) — the
    FOUR angle-free readings of one ``.poly``, worst first in each.

    THE PARALLEL GATE IS GONE.  The three sightings after SPLP each hid in
    a topology the 5-degree edge-pair test could not see:

    * LEMD (13bk) — a patch ring edge 0.0595 mm from and 0.000 deg to a
      water edge: ``vertex_edge``;
    * VMMC (13bt) — a bank foot laid as a BENT TRIPLE on the OSM sea
      chord, ``a -> m -> b`` beside ``a -> b``, sharing BOTH endpoints, so
      every non-adjacent pair test skips it and every parallel test too:
      ``bent_chord``;
    * KCLT (13bu) — a bank node 2.7913 mm from a water edge made
      ``Vector_Map.insert_edge`` SPLIT that edge and mint a node, leaving a
      2.7913 mm constrained WATER segment (481,602 slivers).  The pair is
      at 29.08 deg: ``short_segment`` and ``node_pair`` are what catch it.

    Returns ``{node_pairs, short_segments, bent_chords, vertex_edges}``,
    each a list of dicts carrying ``gap_m`` (the offending distance), the
    markers, the coordinates and — where a neighbouring constrained
    feature gives one — ``slenderness`` (that feature's length over the
    gap: the Steiner cascade Triangle must build).
    """
    nodes, segments = _hairline_read_poly(poly_file)
    m_lat = GEO.lat_to_m
    m_lon = GEO.lon_to_m(lat + 0.5)

    def xy(nid):
        x, y = nodes[nid]
        return (x * m_lon, y * m_lat)

    pts = {nid: xy(nid) for nid in nodes}
    # only CONSTRAINED nodes are the subject: a free ``.node`` point is
    # not something Triangle must recover
    used = {}
    seg_len = {}
    adj = {}
    for idx, (a, b, _mk) in enumerate(segments):
        pa, pb = pts[a], pts[b]
        seg_len[idx] = math.hypot(pb[0] - pa[0], pb[1] - pa[1])
        for nid in (a, b):
            used.setdefault(nid, []).append(idx)
        adj.setdefault(a, {})[b] = idx
        adj.setdefault(b, {})[a] = idx

    def longest_at(nid, skip=()):
        return max((seg_len[i] for i in used.get(nid, ()) if i not in skip),
                   default=0.0)

    cell = max(8.0, 16.0 * spacing_m)
    ngrid = {}
    for nid in used:
        p = pts[nid]
        ngrid.setdefault((int(p[0] // cell), int(p[1] // cell)), []).append(nid)
    sgrid = {}
    for idx, (a, b, _mk) in enumerate(segments):
        pa, pb = pts[a], pts[b]
        for cx in range(int(min(pa[0], pb[0]) // cell),
                        int(max(pa[0], pb[0]) // cell) + 1):
            for cy in range(int(min(pa[1], pb[1]) // cell),
                            int(max(pa[1], pb[1]) // cell) + 1):
                sgrid.setdefault((cx, cy), []).append(idx)

    def near_cells(grid, p):
        cx, cy = int(p[0] // cell), int(p[1] // cell)
        out = []
        for ax in (cx - 1, cx, cx + 1):
            for ay in (cy - 1, cy, cy + 1):
                out.extend(grid.get((ax, ay), ()))
        return out

    def d_pt_seg(p, a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = dx * dx + dy * dy
        t = 0.0 if length <= 0.0 else max(0.0, min(1.0, (
            (p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length))
        return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))

    def row(nid, gap, mk_a, mk_b, extra_len):
        return {"gap_m": float(gap), "marker_a": mk_a, "marker_b": mk_b,
                "lat": nodes[nid][1], "lon": nodes[nid][0],
                "slenderness": (extra_len / gap) if gap > 0.0 else float("inf")}

    # (a) TWO DISTINCT CONSTRAINED NODES within the spacing, not joined by
    #     a segment (that case is (b), and is reported there instead)
    node_pairs = []
    seen_pair = set()
    for nid, p in ((n, pts[n]) for n in used):
        for other in near_cells(ngrid, p):
            if other == nid:
                continue
            key = (nid, other) if nid < other else (other, nid)
            if key in seen_pair:
                continue
            seen_pair.add(key)
            if other in adj.get(nid, ()):
                continue
            q = pts[other]
            gap = math.hypot(p[0] - q[0], p[1] - q[1])
            if gap > spacing_m:
                continue
            node_pairs.append(row(
                nid, gap, segments[used[nid][0]][2], segments[used[other][0]][2],
                max(longest_at(nid), longest_at(other))))

    # (b) A CONSTRAINED SEGMENT SHORTER THAN THE SPACING — two distinct
    #     vertices the law says may never be that close, and the shape
    #     Triangle cascades off (KCLT: 2.7913 mm -> 481,602 slivers)
    short_segments = []
    for idx, (a, b, mk) in enumerate(segments):
        if seg_len[idx] >= spacing_m:
            continue
        short_segments.append(row(
            a, seg_len[idx], mk, mk,
            max(longest_at(a, skip=(idx,)), longest_at(b, skip=(idx,)))))

    # (c) THE DEGENERATE TRIPLE (13bt): a path ``a -> m -> b`` beside the
    #     chord ``a -> b``.  Zero area by construction, and invisible to
    #     every non-adjacent pair test — the bank legs SHARE both endpoints
    bent_chords = []
    seen_mid = set()
    for idx, (a, b, mk) in enumerate(segments):
        pa, pb = pts[a], pts[b]
        length = seg_len[idx]
        if length <= 0.0:
            continue
        for mid, leg in adj.get(a, {}).items():
            if mid == b or b not in adj.get(mid, ()):
                continue
            pm = pts[mid]
            dx, dy = pb[0] - pa[0], pb[1] - pa[1]
            off = abs((pm[0] - pa[0]) * dy - (pm[1] - pa[1]) * dx) / length
            t = ((pm[0] - pa[0]) * dx + (pm[1] - pa[1]) * dy) / (length * length)
            if not (0.0 < t < 1.0) or off >= spacing_m:
                continue
            key = (mid, a, b) if a < b else (mid, b, a)
            if key in seen_mid:
                continue
            seen_mid.add(key)
            r = row(mid, off, mk, segments[leg][2], length)
            r["chord_m"] = length
            bent_chords.append(r)

    # (d) A CONSTRAINED NODE beside a constrained SEGMENT it is not an
    #     endpoint of (13bt (1'): THE SUBJECT IS THE VERTEX) — LEMD's class
    vertex_edges = []
    for nid, p in ((n, pts[n]) for n in used):
        best = None
        for idx in near_cells(sgrid, p):
            a, b, mk = segments[idx]
            if nid in (a, b):
                continue
            gap = d_pt_seg(p, pts[a], pts[b])
            if gap > spacing_m:
                continue
            if best is None or gap < best[0]:
                best = (gap, idx, mk)
        if best is None:
            continue
        gap, idx, mk = best
        r = row(nid, gap, segments[used[nid][0]][2], mk, seg_len[idx])
        r["on_boundary"] = _hairline_on_boundary(nodes, segments[idx])
        vertex_edges.append(r)

    for rows in (node_pairs, short_segments, bent_chords, vertex_edges):
        rows.sort(key=lambda r: r["gap_m"])
    return {"node_pairs": node_pairs, "short_segments": short_segments,
            "bent_chords": bent_chords, "vertex_edges": vertex_edges}


def _hairline_on_boundary(nodes, seg, tol=1.0e-9):
    """13an's ``-Y`` clause: the segment lies ON the tile's outer boundary
    (a tile-relative coordinate of exactly 0 or 1 at both endpoints), where
    Triangle4XP may place no Steiner point, so a wedge beside it can only
    be relieved by splitting the OTHER segment."""
    p, q = nodes[seg[0]], nodes[seg[1]]
    for axis in (0, 1):
        for edge in (0.0, 1.0):
            if abs(p[axis] - edge) < tol and abs(q[axis] - edge) < tol:
                return True
    return False


def hairline_refusals(findings, *, slenderness=HAIRLINE_SLENDERNESS,
                      boundary_gap_m=HAIRLINE_BOUNDARY_GAP_M,
                      degenerate_m=HAIRLINE_DEGENERATE_M,
                      on_edge_m=HAIRLINE_ON_EDGE_M):
    """The UNMESHABLE subset of :func:`hairline_findings`, tagged by kind.

    Two floors, both ASSUMPTIONS calibrated on the four measured sites and
    named as such (a REPORTING threshold, never a law — two runs quoted at
    two thresholds are not comparable):

    * ``degenerate_m`` (10 mm, KCLT 13bu's own bar "constrained segments
      under 10 mm 28 -> 0") — a node pair, a segment or a bent chord this
      close is a shape no mesher can build.  It catches KCLT's 2.7913 mm
      and 0.2401 mm segments and VMMC's 0.0124-0.0497 mm triples, and
      leaves the 2,245 centimetre-scale OSM segments a real tile carries.
    * ``slenderness`` (1e4) — the Steiner cascade a vertex-beside-an-edge
      would force.  LEMD's worst reads 417,901; its own 367 neighbouring
      rings 0.12-0.50 m apart read under 500.
    * ``boundary_gap_m`` (0.1 m) for anything beside the OUTER boundary,
      whatever its slenderness (SPLP 13an: 23.7 mm, 16,298 splits).
    """
    # RULINGS 2026-09-13cj (owner: LEMD refused on app 1.0.328 with 47
    # findings, 45 of them 10-13 mm road/water slivers the core has always
    # meshed): a finding REFUSES only when BOTH floors say unmeshable — under
    # the degenerate gap AND over the slenderness — or when it sits beside
    # the outer boundary (SPLP's class).  Either floor alone is a REPORT.
    out = []
    for kind in ("node_pairs", "short_segments"):
        # a node pair or a constrained segment under the degenerate gap is
        # unmeshable whatever its neighbours (KCLT's 2.79 mm water segment,
        # 481,602 slivers): the gap alone refuses
        for r in findings.get(kind, ()):
            if r["gap_m"] < degenerate_m:
                out.append(dict(r, kind=kind))
    # ... and a vertex ON the edge within the identity quantum is not
    # BESIDE it (``on_edge_m``): the mesher splits the segment at a
    # coincident point and no wedge exists.  Measured: LEMD's five
    # survivors read exactly 0.000 m and its box meshes at 1,617 slivers,
    # CYXY's class; VMMC's real triples are 0.0124 mm, 5,600x the quantum.
    for r in findings.get("bent_chords", ()):
        if (on_edge_m < r["gap_m"] < degenerate_m
                and r["slenderness"] >= slenderness):
            out.append(dict(r, kind="bent_chords"))
    for r in findings.get("vertex_edges", ()):
        if ((on_edge_m < r["gap_m"] < degenerate_m
             and r["slenderness"] >= slenderness)
                or (r.get("on_boundary") and r["gap_m"] < boundary_gap_m)):
            out.append(dict(r, kind="vertex_edges"))
    out.sort(key=lambda r: r["gap_m"])
    return out


def _hairline_mode():
    """``O4_HAIRLINE_PREFLIGHT``: ``report`` (default), ``refuse`` or ``off``."""
    return os.environ.get("O4_HAIRLINE_PREFLIGHT", "report").strip().lower()


def _hairline_preflight_beside(poly_file, tile):
    """The pre-flight started beside Triangle4XP, or ``None`` to run it
    first.  Only a REPORT can wait for the mesher: it never stops the
    tile, so the seconds it reads the ``.poly`` need not come before the
    run (#1264); ``refuse`` keeps it in front, where it can end the step."""
    if _hairline_mode() != "report":
        return None
    return OVERLAP.beside(hairline_preflight, poly_file, tile,
                          what="hairline pre-flight")


def hairline_preflight(poly_file, tile):
    """§39 (3): audit the assembled ``.poly`` before Triangle4XP.

    Returns 1 to proceed, 0 to refuse the tile.  Every refused finding is
    named — its kind, its gap, its markers and its coordinates — so the
    derivation site is identifiable without a second run.
    """
    # DEFAULT REPORT (RULINGS 2026-09-13cj): until the shore weld covers
    # every foreign constrained edge (lane v2hairline round 2), a refusal
    # would block the owner's tile on geometry the emitter cannot yet fix;
    # the findings are printed and censused (`hairline_pair`, CRITICAL).
    # ``O4_HAIRLINE_PREFLIGHT=refuse`` is the law's mode and returns as the
    # default when round 2's bars hold.
    mode = _hairline_mode()
    if mode == "off":
        return 1
    try:
        findings = hairline_findings(poly_file, tile.lat)
    except Exception as error:                              # pragma: no cover
        UI.vprint(1, "   WARNING: hairline pre-flight skipped:",
                  f"{type(error).__name__}: {error}")
        return 1
    bad = hairline_refusals(findings)
    UI.vprint(1, "-> Hairline pre-flight (§39 (3)): "
                 + ", ".join(f"{k} {len(v)}" for k, v in findings.items())
                 + f" within {HAIRLINE_SPACING_M} m; {len(bad)} UNMESHABLE.")
    if not bad:
        return 1
    for row in bad[:20]:
        UI.vprint(0, "   HAIRLINE  {:<14s} gap {:10.4f} mm  markers {}/{}  "
                     "slenderness {:.0f}  at {:.9f},{:.9f}"
                  .format(row["kind"], row["gap_m"] * 1000.0,
                          row["marker_a"], row["marker_b"],
                          row["slenderness"],
                          tile.lat + row["lat"], tile.lon + row["lon"]))
    if len(bad) > 20:
        UI.vprint(0, f"   ... and {len(bad) - 20} more")
    if mode == "report":
        UI.vprint(0, "   O4_HAIRLINE_PREFLIGHT=report: building anyway.")
        return 1
    UI.lvprint(0, "\nERROR: the assembled .poly is UNMESHABLE (§39 (3), owner "
                  "RULINGS 2026-09-13bk/13bt/13bu): {} finding(s) — a "
                  "constrained node, segment or bent chord inside "
                  "{} m of another.  Triangle4XP fills each wedge with a "
                  "Steiner cascade: LEMD 2,301,676 sliver triangles, KCLT "
                  "1,232,247, VMMC 376,041.  Fix the derivation site, or set "
                  "O4_HAIRLINE_PREFLIGHT=report to build it anyway.\n"
               .format(len(bad), HAIRLINE_SPACING_M))
    UI.tile_failure("mesh_refused",
                    "the assembled .poly is unmeshable: %d finding(s)"
                    % len(bad))
    return 0


# THE INSET-BOX MESH RULE (#233, lane meshbox233).  Triangle4XP splits a
# triangle while ``maxedge * maxcurv * weight > curvature_tol``
# (``Utils/src/Triangle4XP.c`` ``triunsuitable``): ``curvature_tol`` c
# bounds the TURN ``L * k`` of an edge L over curvature k, so the flat
# facet sags ``L^2 k / 8 = L * c / 8`` under the surface at the split
# boundary — c is eight times the permitted sag-to-edge ratio.
# ``curvature_tol`` is the tolerance of the 1 arc-second base class
# (30 m: ``O4_Elevation_Level.LEVEL_GRID_FACTORS[30] == 1``).  Inside an
# airport's elevation-inset box the surface IS the inset, so the box is
# held to the inset's own class by the same ratio:
#
#     inset_box_curv_tol = curvature_tol * resolution_m / 30 m
#     weight             = 30 m / resolution_m          (never below 1)
#
# i.e. the sag the base class is allowed on an edge shrinks with the
# posting: at the default curvature_tol 2.0 a 30 m surface may sag 30 m
# on a 120 m edge, a 1 m lidar inset 1 m.  1 m -> weight 30, 5 m -> 6,
# 10 m -> 3, and a 30 m (or coarser) inset -> 1: NOTHING changes, so a
# tile with no inset finer than the base class keeps today's weight map
# byte for byte.  The extent is the box the inset raster DELIVERS (never
# a literal), the resolution the one its data honestly carries, and the
# weight only ever tightens what the cell already holds (``maximum``).
#
# On a tile whose mesh is bound by ``limit_tris`` (KASE at
# elevation_level 10 wants > 4.6 M triangles against a 3.0 M budget) the
# weight is in effect the box's PRIORITY for the budget: Triangle4XP
# serves bad triangles by ``ratio * area`` and stops when the Steiner
# points run out, so the total stays where it was and the box is served
# first.  A sag-true weight (``c / sqrt(8 tol K)`` per cell from the
# raster's own curvature) was measured and REFUTED for that reason: it
# is right on an unbound tile and loses the queue on a bound one
# (KASE box centroid p95 3.9 m against 1.7 m for this rule).
INSET_BOX_REFERENCE_CLASS_M = 30.0


def inset_box_curv_weight(resolution_m):
    """The curv_tol weight of an inset box whose data carries
    ``resolution_m`` (>= 1: never looser than the tile's own rule)."""
    return max(INSET_BOX_REFERENCE_CLASS_M / float(resolution_m), 1.0)


def _raise_box_curv_weight(tile, weight_array, box, weight):
    """Raise ``weight_array`` (the 1001 x 1001 per-tile grid) over ``box``
    (``(west, south, east, north)``, EPSG:4326) to ``weight`` where that
    is tighter than what the cell already holds (the airport rectangle's
    cell arithmetic).  Returns the number of cells raised."""
    slices = DATA_POSTING.box_cell_slices(tile, box)
    if slices is None:
        return 0
    weight = numpy.float32(weight)
    cells = weight_array[slices]
    raised = int((cells < weight).sum())
    numpy.maximum(cells, weight, out=cells)
    return raised


def apply_inset_box_curv_weights(tile, weight_array, inset_boxes):
    """Raise ``weight_array`` over each ``(box, resolution_m, ...)`` of
    ``inset_boxes`` (``box`` = ``(west, south, east, north)``, EPSG:4326)
    to :func:`inset_box_curv_weight` where that is tighter than what the
    cell already holds.  Returns the number of cells raised."""
    raised = 0
    for entry in inset_boxes:
        (box, resolution_m) = (entry[0], entry[1])
        if not resolution_m or resolution_m <= 0:
            continue
        weight = inset_box_curv_weight(resolution_m)
        if weight <= 1.0:
            continue
        raised += _raise_box_curv_weight(tile, weight_array, box, weight)
    return raised


# THE HOLD'S WEIGHT (#2053 round 3, ``auto_patch_v2.airport.terrain_cut``
# THE HOLD): over the plan of an object the mesh holds the cut ground
# under (a ground object carrying riders), Triangle4XP refines to one
# posting wherever the cut ground steps by the owner's ground visibility
# bar (0.5 m, 2026-10-15): refinement asks ``maxedge * K * w > curv_tol``,
# and a step ``s`` over one posting ``p`` is ``K ~ s / p**2``, so
# ``w = curv_tol * p / HOLD_STEP_M`` (about 41 at SBRJ: tol 2, p 10.3 m).
HOLD_STEP_M = 0.5


def _hold_curv_weight(tile):
    """The weight over a held plan (above): from the tile raster's own
    posting (the geometric mean of its two spacings, Triangle4XP's floor)."""
    dem = tile.dem
    px = (dem.x1 - dem.x0) / (dem.nxdem - 1) * GEO.lon_to_m(tile.lat)
    py = (dem.y1 - dem.y0) / (dem.nydem - 1) * GEO.lat_to_m
    return max(float(tile.curvature_tol) * math.sqrt(px * py) / HOLD_STEP_M, 1.0)


def _apply_hold_curv_weights(tile, weight_array):
    """Raise the weight over every held plan of the tile (above), outside
    the airport switch: the hold is the cut's guarantee, not a density
    preference.  Never raises."""
    try:
        import auto_patch.terrain_cut_stage as TERRAIN_CUT
        boxes = TERRAIN_CUT.held_boxes(tile)
        if not boxes:
            return 0
        weight = _hold_curv_weight(tile)
        prior = weight_array.copy()
        raised = sum(_raise_box_curv_weight(tile, weight_array, b, weight) for b in boxes)
        # #2077 round 3 R2': a fill record's box leaves the water's cells
        # at their weight (the water's triangles are the control's)
        rows, cols = TERRAIN_CUT.wet_weight_cells(tile)
        if len(rows):
            weight_array[rows, cols] = prior[rows, cols]
            UI.vprint(1, "-> %d weight cell(s) over mapped water kept at their weight "
                      "(#2077 R2')." % len(rows))
    except Exception as error:
        UI.vprint(1, "   WARNING: the hold's weight boxes unreadable:", str(error))
        return 0
    UI.vprint(1, "-> Modifying curv_tol weight map over %d held object plan(s) "
              "(weight %.1f, %d cells, #2053)." % (len(boxes), weight, raised))
    return raised


def build_curv_tol_weight_map(tile, weight_array):
    if tile.apt_curv_tol != tile.curvature_tol and tile.apt_curv_tol > 0:
        UI.vprint(
            1, "-> Modifying curv_tol weight map according to runway locations."
        )
        try:
            f = open(FNAMES.apt_file(tile), "rb")
            dico_airports = pickle.load(f)
            f.close()
        except:
            UI.vprint(
                1,
                "   WARNING: File",
                FNAMES.apt_file(tile),
                "is missing (erased after Step 1?), cannot check airport info ",
                "for upgraded zoomlevel.",
            )
            dico_airports = {}
        for airport in dico_airports:
            (xmin, ymin, xmax, ymax) = dico_airports[airport]["boundary"].bounds
            x_shift = 1000 * tile.apt_curv_ext * GEO.m_to_lon(tile.lat)
            y_shift = 1000 * tile.apt_curv_ext * GEO.m_to_lat
            colmin = max(round((xmin - x_shift) * 1000), 0)
            colmax = min(round((xmax + x_shift) * 1000), 1000)
            rowmax = min(round(((1 - ymin) + y_shift) * 1000), 1000)
            rowmin = max(round(((1 - ymax) - y_shift) * 1000), 0)
            weight_array[rowmin : rowmax + 1, colmin : colmax + 1] = (
                tile.curvature_tol / tile.apt_curv_tol
            )
        # The inset boxes ride the SAME owner switch as the airport rule
        # (apt_curv_tol == curvature_tol or 0 turns airport density off).
        try:
            inset_boxes = INSETS.baked_inset_boxes(tile)
        except Exception as error:
            UI.vprint(1, "   WARNING: inset boxes unreadable for the "
                      "curv_tol weight map:", str(error))
            inset_boxes = []
        raised = apply_inset_box_curv_weights(tile, weight_array, inset_boxes)
        if raised:
            UI.vprint(
                1, "-> Modifying curv_tol weight map according to airport "
                "elevation inset boxes (%d cells)." % raised
            )
    _apply_hold_curv_weights(tile, weight_array)
    if tile.coast_curv_tol != tile.curvature_tol:
        UI.vprint(
            1,
            "-> Modifying curv_tol weight map according to coastline location.",
        )
        sea_layer = OSM.OSM_layer()
        custom_coastline = FNAMES.custom_coastline(tile.lat, tile.lon)
        custom_coastline_dir = FNAMES.custom_coastline_dir(tile.lat, tile.lon)
        if os.path.isfile(custom_coastline):
            UI.vprint(1, "    * User defined custom coastline data detected.")
            sea_layer.update_dicosm(
                custom_coastline, input_tags=None, target_tags=None
            )
        elif os.path.isdir(custom_coastline_dir):
            UI.vprint(
                1,
                "    * User defined custom coastline data detected ",
                "(multiple files).",
            )
            for osm_file in os.listdir(custom_coastline_dir):
                UI.vprint(2, "      ", osm_file)
                sea_layer.update_dicosm(
                    os.path.join(custom_coastline_dir, osm_file),
                    input_tags=None,
                    target_tags=None,
                )
                sea_layer.write_to_file(custom_coastline)
        else:
            queries = ['way["natural"="coastline"]']
            tags_of_interest = []
            if not OSM.OSM_queries_to_OSM_layer(
                queries,
                sea_layer,
                tile.lat,
                tile.lon,
                tags_of_interest,
                cached_suffix="coastline",
            ):
                return 0
        for nodeid in sea_layer.dicosmn:
            (lonp, latp) = [float(x) for x in sea_layer.dicosmn[nodeid]]
            if (
                lonp < tile.lon
                or lonp > tile.lon + 1
                or latp < tile.lat
                or latp > tile.lat + 1
            ):
                continue
            x_shift = 1000 * tile.coast_curv_ext * GEO.m_to_lon(tile.lat)
            y_shift = tile.coast_curv_ext / (111.12)
            colmin = max(round((lonp - tile.lon - x_shift) * 1000), 0)
            colmax = min(round((lonp - tile.lon + x_shift) * 1000), 1000)
            rowmax = min(round((tile.lat + 1 - latp + y_shift) * 1000), 1000)
            rowmin = max(round((tile.lat + 1 - latp - y_shift) * 1000), 0)
            weight_array[
                rowmin : rowmax + 1, colmin : colmax + 1
            ] = numpy.maximum(
                weight_array[rowmin : rowmax + 1, colmin : colmax + 1],
                tile.curvature_tol / tile.coast_curv_tol,
            )
        del sea_layer
    # It could be of interest to write the weight file as a png for user
    # editing from PIL import Image
    # Image.fromarray((weight_array!=1).astype(numpy.uint8)*255).save(
    # 'weight.png')
    return


################################################################################
# Triangle's .ele format declares the triangle ATTRIBUTE column REAL, and
# Triangle4XP does write a genuine float in it when it had to mesh inside a
# degenerate sliver: tile +25+051 came back with two triangles carrying the
# attribute 1.4375, whose four corners are one and the same point down to the
# 11th decimal.  Vertex index columns are always ints and keep being read as
# such; only the attribute needs the real reading.  A NON-integral attribute
# is a measured degeneracy -- no combination of the dico_attributes bits can
# be meant by it -- so the triangle gets the dummy attribute, which asks for
# no post-treatment at all.  For a sliver whose corners are the same point to
# within a micron that is not an approximation, it is exact.
ATTRIBUTE_INTEGRAL_TOL = TRI_IO.ATTRIBUTE_INTEGRAL_TOL


def read_triangle_attribute(text):
    """Read one triangle attribute column: (attribute, is_integral).

    The attribute comes back as an int in both integral cases -- plain
    integer text ("16") and an integral real ("16.0").  Anything else the
    REAL column may legally hold (a fractional value like "1.4375", or a
    non-finite one) reports the dummy attribute and False.  The whole-column
    form the mesh readers use is ``O4_Triangle_IO.triangle_attributes``.
    """
    try:
        return (int(text), True)
    except ValueError:
        pass
    (attribute, integral) = TRI_IO.triangle_attributes(
        [float(text)], VECT.Vector_Map.dico_attributes["DUMMY"])
    return (int(attribute[0]), bool(integral[0]))


################################################################################
# R18-1b — NO VERTEX INSIDE A PATCH FACE ANSWERS WITH DEM
# (Fable lead amendment 1, 2026-08-12, docs/specs/round18-heca-mesh-and-
# pads-spec.md, on the round-18 refutation of the seeding hypothesis).
#
# THE DEFECT, measured interventionally on +30+031: every one of the
# 3,204 faces in HECA's patch coverage is INTERP_ALT-seeded (the round's
# sub-cell seeding pass adds ZERO), and the hill at 30.1170578,
# 31.4098155 still stood at 98.05 m inside an 86 m apron, with 54 free
# interior vertices more than 3 m above their 8 nearest patch nodes.
# The cause is the treatment itself: for an INTERP_ALT triangle the loop
# below assigns each vertex ITS OWN carried vector altitude
# (``vertices[6v+2] = vertices[6v+5]``).  For a vertex the vector map
# authored — a patch ring node, a road ribbon node — that value IS the
# patched surface.  For a FREE INTERIOR vertex, one Triangle4XP inserted
# to refine the face, it is the DEM the mesher sampled.  So the flood
# marks the face correctly and then hands its interior back to the DEM.
#
# THE LAW: such a vertex takes its altitude INTERPOLATED FROM THE
# PATCH-VALUED VERTICES of its face.  Implemented as the discrete
# HARMONIC extension over the INTERP_ALT sub-mesh: the authored vertices
# are Dirichlet data, every free vertex is the (uniformly) weighted mean
# of its neighbours, solved exactly as one sparse linear system.  That
# is planar on a face whose authored boundary is planar (it reproduces
# the plane exactly), smooth across a face whose boundary is not,
# deterministic, and costs one solve over the free vertices alone.
# No new marker, no new attribute, nothing written for any vertex the
# vector map authored.
_INTERPOLATED_INTERIOR_REPORT = {}


def interpolate_free_interior_altitudes(
    vertices, triangles, patch_valued_indices, report=None,
):
    """Harmonic-extend the PATCH-VALUED altitudes over everything else.

    ``vertices``   — the flat 6-per-vertex array
                     ``post_process_nodes_altitudes`` loads.  Column 5 is
                     each vertex's carried vector altitude; this function
                     writes column 5 ONLY, for free vertices only, and
                     the caller's existing ``z = column 5`` assignment
                     then does what it always did.  Every patch-valued
                     vertex comes out byte-identical.
    ``triangles``  — the INTERP_ALT-treated triangles, as
                     ``(v1, v2, v3)`` index tuples.
    ``patch_valued_indices`` — the vertices ON A PATCH RING, i.e. the
                     Dirichlet data.  MEASURED, not inferred from the
                     index: the first cut of this used "index below the
                     input-vertex count", which is the vector map's
                     AUTHORED set — and that set includes the orthogrid
                     and gluing-network nodes, which carry the DEM.
                     HECA's hill vertex is exactly one of those (input
                     node 138790, carried altitude 99.33 m, all four
                     incident edges DUMMY), so it was classified
                     untouchable and kept the DEM while 12,936 genuine
                     Steiner points were fixed.  A vertex is
                     patch-valued when it is an endpoint of a
                     ``PATCH_RING_MARKER`` edge — the amendment's own
                     words, "on a patch ring / constrained edge carrying
                     a patch value".

    A free vertex in a component that reaches NO patch-valued vertex has
    no data to interpolate from and keeps its own value — reported,
    never silent, as a legitimate survivor.  That is also what leaves a
    road ribbon outside any patch byte-unchanged.

    Returns the number of free vertices whose altitude was replaced.
    """
    if patch_valued_indices is None or not triangles:
        return 0
    import numpy as _np
    from scipy.sparse import coo_matrix
    from scipy.sparse.linalg import spsolve

    # The sub-mesh: every vertex an INTERP_ALT triangle touches, and
    # every edge of those triangles.
    tri = _np.asarray(sorted(triangles), dtype=_np.int64)
    edges = _np.vstack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
    edges.sort(axis=1)
    edges = _np.unique(edges, axis=0)
    touched = _np.unique(tri)
    patch_valued = _np.zeros(int(touched.max()) + 1, dtype=bool)
    fixed = _np.asarray(sorted(patch_valued_indices), dtype=_np.int64)
    fixed = fixed[(fixed >= 0) & (fixed < patch_valued.size)]
    if fixed.size == 0:
        if report is not None:
            report.update({"free": 0, "solved": 0, "isolated": 0,
                           "non_finite": 0})
        return 0
    patch_valued[fixed] = True
    free = touched[~patch_valued[touched]]
    if free.size == 0:
        if report is not None:
            report.update({"free": 0, "solved": 0, "isolated": 0})
        return 0

    # Compact indexing over the free vertices; patch-valued vertices
    # stay in the right-hand side as Dirichlet data.
    position = _np.full(int(touched.max()) + 1, -1, dtype=_np.int64)
    position[free] = _np.arange(free.size)
    a, b = edges[:, 0], edges[:, 1]
    a_free = position[a] >= 0
    b_free = position[b] >= 0

    rows, cols, data = [], [], []
    rhs = _np.zeros(free.size)
    # Degree (the diagonal) counts EVERY incident edge, so a patch-valued
    # neighbour pulls exactly as hard as a free one — that is what makes
    # the result the harmonic extension rather than a free-only average.
    degree = _np.zeros(free.size)
    both = a_free & b_free
    _np.add.at(degree, position[a[both]], 1.0)
    _np.add.at(degree, position[b[both]], 1.0)
    rows.extend(position[a[both]])
    cols.extend(position[b[both]])
    data.extend([-1.0] * int(both.sum()))
    rows.extend(position[b[both]])
    cols.extend(position[a[both]])
    data.extend([-1.0] * int(both.sum()))

    # MIXED edges (one patch-valued endpoint, one free) carry the
    # Dirichlet data.  ONE branch, written without assuming which side is
    # which — a two-branch version leaves half of it permanently
    # unexecuted, and unexecuted code is code no twin can check.
    #
    # ``authored_neighbours`` is counted SEPARATELY from ``rhs`` on
    # purpose: a patch-valued neighbour whose altitude is exactly 0.0 m
    # contributes nothing to the right-hand side, so "rhs is still zero"
    # cannot mean "no Dirichlet data" — an airport at sea level would
    # have had its whole interior declared isolated and left on the DEM.
    authored_neighbours = _np.zeros(free.size)
    mixed = a_free ^ b_free
    free_side = _np.where(a_free[mixed], a[mixed], b[mixed])
    authored_side = _np.where(a_free[mixed], b[mixed], a[mixed])
    _np.add.at(degree, position[free_side], 1.0)
    _np.add.at(authored_neighbours, position[free_side], 1.0)
    _np.add.at(rhs, position[free_side], vertices[6 * authored_side + 5])

    # A free vertex whose component never touches a patch-valued vertex has
    # no Dirichlet data at all.  Pin it to its own current value: the
    # system stays non-singular and the vertex is reported untouched.
    reachable = authored_neighbours > 0
    isolated = _np.zeros(free.size, dtype=bool)
    if not reachable.all():
        # Propagate reachability along free-free edges (the component
        # test) — a few sparse sweeps, bounded by the component diameter.
        adjacency = coo_matrix(
            (_np.ones(int(both.sum()) * 2),
             (_np.concatenate([position[a[both]], position[b[both]]]),
              _np.concatenate([position[b[both]], position[a[both]]]))),
            shape=(free.size, free.size)).tocsr()
        seen = reachable.copy()
        while True:
            grown = seen | (adjacency.dot(seen.astype(float)) > 0)
            if grown.sum() == seen.sum():
                break
            seen = grown
        isolated = ~seen
        if isolated.any():
            index = _np.nonzero(isolated)[0]
            degree[index] += 1.0
            rhs[index] += vertices[6 * free[index] + 5]

    rows.extend(range(free.size))
    cols.extend(range(free.size))
    data.extend(degree + 1e-12)          # keeps a 0-degree row solvable
    laplacian = coo_matrix(
        (data, (rows, cols)), shape=(free.size, free.size)).tocsr()
    solution = spsolve(laplacian, rhs)
    solution = _np.asarray(solution).ravel()
    good = _np.isfinite(solution)
    changed = good & ~isolated
    vertices[6 * free[changed] + 5] = solution[changed]
    isolated_components = 0
    if report is not None and isolated.any():
        # RULINGS 2026-09-13cp: the report NAMES the components with no
        # authored vertex, not only the vertex count — 371 of them at
        # LEMD on 1.0.329 was the signature nobody could see.
        from scipy.sparse.csgraph import connected_components as _cc
        adj = coo_matrix(
            (_np.ones(int(both.sum()) * 2),
             (_np.concatenate([position[a[both]], position[b[both]]]),
              _np.concatenate([position[b[both]], position[a[both]]]))),
            shape=(free.size, free.size)).tocsr()
        n_comp, labels = _cc(adj, directed=False)
        isolated_components = int(len(set(labels[isolated].tolist())))
    if report is not None:
        report.update({"free": int(free.size),
                       "solved": int(changed.sum()),
                       "isolated": int(isolated.sum()),
                       "isolated_components": isolated_components,
                       "non_finite": int((~good).sum()),
                       # The vertices this call MOVED, for the leak
                       # detector below: a containment claim has to be
                       # checked against what actually moved, never
                       # against what the caller believes it passed in.
                       "changed_indices": free[changed]})
    return int(changed.sum())


# PATCH_RING_MARKER, mirrored from ``O4_Vector_Map`` (importing it here
# would close an import cycle: the vector map is the mesh's producer).
# ``tests/test_r18_free_interior_altitudes.py`` twin-asserts the two
# agree, so a change on either side fails a test rather than silently
# re-scoping this law.
PATCH_RING_MARKER = (
    VECT.Vector_Map.dico_attributes["WATER"]
    | VECT.Vector_Map.dico_attributes["SEA"]
    | VECT.Vector_Map.dico_attributes["SEA_EQUIV"]
    | VECT.Vector_Map.dico_attributes["INTERP_ALT"]
)


def patch_valued_vertex_indices(tile, vertices):
    """The 0-based output-vertex indices that carry a PATCH value.

    A vertex is patch-valued exactly when it is an endpoint of a
    ``PATCH_RING_MARKER`` edge of the input ``.poly`` — that marker is
    what ``include_patches`` stamps on a closed patch way, and nothing
    else wears it.  MEASURED at +30+031: 39,260 of the 157,208 input
    nodes.  Everything else inside an INTERP_ALT face — the orthogrid
    nodes, the gluing network, the road ribbons, and every point the
    mesher inserted — is free, which is the point: HECA's hill was an
    ORTHOGRID node carrying 99.33 m with four DUMMY edges, and any
    discriminator based on "the vector map authored it" protects it.

    Input node ids are 1-based and Triangle writes the input vertices
    first, in order, so id ``i`` is output vertex ``i - 1``.  That is
    VERIFIED against the coordinates rather than trusted; a mismatch
    returns ``None``, which disables the interpolation and leaves the
    historical behaviour, with one loud line.

    Returns ``None`` when it cannot be established.
    """
    found = _patch_ring_vertex_indices(tile, vertices)
    return None if found is None else found[0] | found[1]


def _patch_ring_vertex_indices(tile, vertices, *, quiet=False):
    """``(ring, clamped)``: the 0-based endpoints of the input ``.poly``'s
    ``PATCH_RING_MARKER`` edges, and the input vertices the mesher clamped
    onto the tile edge (see :func:`patch_valued_vertex_indices`, their
    union).  ``None`` when it cannot be established -- loudly unless
    ``quiet``."""
    try:
        nodes = TRI_IO.read_node_text(FNAMES.input_node_file(tile))
        count = nodes.n_vertices
        if count <= 0 or 6 * count > len(vertices):
            return None
        (moved, clamped) = _input_order_check(
            nodes.xy, vertices[0:6 * count:6], vertices[1:6 * count:6])
        if moved.any():
            if quiet:
                return None
            UI.lvprint(
                1,
                "WARNING: the mesher did not preserve the input "
                f"vertex order at index {int(moved.argmax())} — the "
                "free-interior interpolation (R18-1b) is DISABLED "
                "for this tile and interior vertices keep the DEM.")
            return None
        # #1296: a vertex the mesher clamped onto the tile edge is
        # BOUNDARY — it keeps its carried value (Dirichlet), never
        # re-valued from the interior.
        ring = set()
        for a, b in _patch_ring_edges(tile):
            ring.add(a)
            ring.add(b)
        return (ring, set(numpy.flatnonzero(clamped).tolist()))
    except Exception as error:
        if quiet:
            return None
        UI.lvprint(
            1,
            "WARNING: could not read the vector inputs to find the "
            "patch-valued vertices — the free-interior interpolation "
            "(R18-1b) is disabled:", str(error))
        return None


def _input_order_check(input_xy, out_x, out_y):
    """``(moved, clamped)`` boolean arrays over the input vertices.

    Triangle4XP writes every input vertex at its own index, CLAMPED to
    the tile's unit square (patch ways may run beyond the tile edge —
    #1296, SPJC: 475 of them).  A vertex is ``clamped`` when it lay
    outside the square and came out exactly at its clamped position; it
    is ``moved`` (the order check fails) when it came out anywhere else.
    """
    inside = ((input_xy >= 0.0) & (input_xy <= 1.0)).all(axis=1)
    target = numpy.clip(input_xy, 0.0, 1.0)
    moved = (target[:, 0] != out_x) | (target[:, 1] != out_y)
    return (moved, ~inside & ~moved)


# ── R18-1b amendment (lane v2lemd3, 2026-09-06): A VERTEX THE MESHER
# INSERTED ON A PATCH RING SEGMENT CARRIES THE RING'S VALUE THERE ──────
#
# THE DEFECT, measured on the OTHH +25+051 tile (lane v2othh3's build,
# 2026-09-06 08:45): every emitted basin floor ring is flat (z spread
# 0.000 on all 12 faces) and NO free vertex stands inside any floor face,
# yet the mesh inside 6 of the 12 floors is not flat — on the Drainage
# floors (shapeIDs 863/865/867/869/874/879/881) mesher-inserted vertices
# stand +1.09..+1.80 m above the floor, on the two Dewatering floors
# (871/876) +6.28 / +7.78 m.  Every one of them lies ON a floor ring
# SEGMENT: Triangle4XP runs with ``-Y`` (no Steiner points on the OUTER
# boundary only), so it may split an interior constrained segment to
# meet the quality bound, and the split vertex is (a) not an endpoint of
# any input ``PATCH_RING_MARKER`` edge, hence FREE under
# ``patch_valued_vertex_indices``, and (b) adjacent to the triangles on
# BOTH sides of the ring — the floor face and the at-grade void outside
# it.  The harmonic extension then averages the floor's value with the
# rim's, and the split vertex (and the floor triangles it belongs to)
# stands up to half the trench depth above the floor: the object plate
# seated on the floor is poked through.
#
# THE LAW: such a vertex IS on the patch ring — it takes the ring's own
# value at that point, the linear interpolation between the segment's
# two authored endpoints (what a constrained edge means), and joins the
# Dirichlet set.  Nothing is written for any vertex the vector map
# authored; a vertex the mesher inserted OFF every ring segment (a
# circumcenter) stays free exactly as before.  The membership test is
# GEOMETRIC (Triangle's ``-B`` drops the output boundary markers and
# ``-P`` the output poly): a candidate is on a segment when it lies
# within ``PATCH_SEGMENT_SPLIT_TOLERANCE`` of it — 1e-9 degrees, ~0.1 mm,
# against a split point Triangle computes on the segment to 1e-16 and
# writes at 17 significant digits.
PATCH_SEGMENT_SPLIT_TOLERANCE = 1e-9


def _patch_ring_edges(tile):
    """The ``PATCH_RING_MARKER`` edges of the input ``.poly`` as 0-based
    ``(a, b)`` endpoint pairs (raises when unreadable)."""
    return [tuple(edge) for edge in
            _poly_segments_marked(tile, PATCH_RING_MARKER).tolist()]


def _poly_segments_marked(tile, marker):
    """The 1-based ``.poly`` segments whose marker is exactly ``marker``,
    as 0-based ``(m, 2)`` endpoints, in file order."""
    (segments, markers) = TRI_IO.read_poly_segments(
        FNAMES.input_poly_file(tile))
    if markers is None:
        return segments[:0] - 1
    return segments[markers == marker] - 1


def patch_segment_split_values(tile, vertices, triangles, patch_valued,
                               tolerance=PATCH_SEGMENT_SPLIT_TOLERANCE):
    """``{vertex index: ring value}`` for every vertex of ``triangles``
    that is NOT patch-valued, was INSERTED by the mesher (index at or
    beyond the input vertex count) and lies on a ``PATCH_RING_MARKER``
    segment of the input ``.poly`` — the value is the linear
    interpolation of the segment's two endpoints' carried altitudes
    (column 5) at the vertex's projection onto the segment.  Empty when
    there is nothing to do; ``None`` (with one loud line) when the
    inputs cannot be read.  Writes nothing."""
    if not triangles or not patch_valued:
        return {}
    import numpy as _np
    import shapely as _sh
    try:
        count = TRI_IO.read_node_count(FNAMES.input_node_file(tile))
        edges = _patch_ring_edges(tile)
    except Exception as error:
        UI.lvprint(
            1,
            "WARNING: could not read the vector inputs to find the "
            "mesher-inserted vertices on patch ring segments — they keep "
            "the free-interior treatment:", str(error))
        return None
    if not edges:
        return {}
    tri = _np.asarray(sorted(triangles), dtype=_np.int64)
    touched = _np.unique(tri)
    fixed = _np.asarray(sorted(patch_valued), dtype=_np.int64)
    mask = _np.zeros(int(touched.max()) + 1, dtype=bool)
    mask[fixed[(fixed >= 0) & (fixed < mask.size)]] = True
    candidates = touched[(touched >= count) & ~mask[touched]]
    if candidates.size == 0:
        return {}
    ends = _np.asarray(edges, dtype=_np.int64)
    ax, ay = vertices[6 * ends[:, 0]], vertices[6 * ends[:, 0] + 1]
    bx, by = vertices[6 * ends[:, 1]], vertices[6 * ends[:, 1] + 1]
    segments = _sh.linestrings(
        _np.stack([_np.stack([ax, ay], axis=1), _np.stack([bx, by], axis=1)], axis=1))
    points = _sh.points(vertices[6 * candidates], vertices[6 * candidates + 1])
    tree = _sh.STRtree(segments)
    hit_pt, hit_seg = tree.query(points, predicate="dwithin", distance=tolerance)
    out = {}
    best = {}
    for k, s in zip(hit_pt.tolist(), hit_seg.tolist()):
        index = int(candidates[k])
        px, py = vertices[6 * index], vertices[6 * index + 1]
        dx, dy = bx[s] - ax[s], by[s] - ay[s]
        length2 = dx * dx + dy * dy
        if length2 <= 0.0:
            continue
        t = ((px - ax[s]) * dx + (py - ay[s]) * dy) / length2
        t = min(1.0, max(0.0, t))
        # the distance to the segment decides between two hits (a
        # vertex near a ring corner): the nearer segment is its own
        off = abs((px - ax[s]) * dy - (py - ay[s]) * dx) / (length2 ** 0.5)
        if index in best and best[index] <= off:
            continue
        best[index] = off
        za = vertices[6 * ends[s, 0] + 5]
        zb = vertices[6 * ends[s, 1] + 5]
        out[index] = float(za + t * (zb - za))
    return out


# ── THE ENGINE BLENDS THE BANK (owner RULINGS 2026-09-09p (1) /
# 2026-09-09t; spec docs/specs/auto-patch-v2/design-surface-spec.md §13) ─
#
# THE DEFECT.  A v2 patch stands off the raw DEM (no DEM term anywhere in
# the design sheet), so outside every boundary ring it emits a BANK: a
# closed ``o4_feature=bank_foot`` ring ON the DEM, 1:3 down (or up) from
# the design ring at its daylight point.  The ground between the two —
# the BANK ANNULUS — is a RULED surface: linear in plan distance from the
# ring to the foot.  ``interpolate_free_interior_altitudes`` is a GRAPH-
# harmonic extension, not a metric one, so with the few free vertices
# Triangle4XP puts in the annulus its isolines crowd against the shorter
# (inner) boundary: measured on the HECA transect at 111 % of grade
# against the ring where the authored bank is 33 %, then 46 %, then 104 %.
#
# WHAT WAS TRIED AND WITHDRAWN.  The emitter authored the face with
# INTERMEDIATE LEVEL RINGS (09f-1/09h/09i/09j), so the mesh had vertices
# to interpolate between.  RULINGS 2026-09-09t measured the cost: a level
# ring at plan distance ``t`` degenerates onto the FOOT wherever the bank
# is narrower than ``t`` and re-emits the foot's own edges as a second
# constrained segment on the same nodes.  Triangle's segment recovery
# spins forever at HECA (1 h 40 min in formskeleton -> insertsegment ->
# scoutsegment -> finddirection) and errors at HEAZ
# ("segmentintersection(): Topological inconsistency"), and the squeeze
# survives every spacing anyway.  The level rings are DELETED.
#
# THE LAW — THE FIELD RUNS ALONG THE RING'S NORMAL (owner RULINGS
# 2026-09-09ab, superseding 09t's nearest-boundary form).  Inside a bank
# annulus a FREE vertex takes
#
#     z(v) = z_ring(p) + (z_foot(p) - z_ring(p)) * min(1, d(v, ring) / D(p))
#
# with ``p`` the nearest point of the DESIGN coverage boundary, ``D(p)``
# THAT RING STATION'S daylight foot distance and ``z_foot(p)`` that
# station's foot altitude.  Both ends of the ratio therefore belong to
# ONE ray, so the slope along every normal is exactly the ring-to-foot
# slope the daylight line already bounded at 1:3 — and never steeper
# where the band pinches.
#
# WHY THE FORM CHANGED.  09t's field divided by ``d_in + d_out`` with
# ``d_out`` the distance to the NEAREST foot, which is a different ring
# station wherever the annulus pinches: measured on the HECA transect
# (RULINGS 2026-09-09ab), three stations whose nearest annulus boundary
# was the design ring at 0.5-7 m while their foot stood ~57 m away read
# 0.459 / 0.533 / 0.533 against a 0.35 bar — steep BY CONSTRUCTION of the
# field, not by the mesh.
#
# HOW THE MESH SIDE RECOVERS ``D(p)`` AND ``z_foot(p)``.  By RAY-CASTING
# the ring's OUTWARD NORMAL at ``p`` against the foot linework it already
# reads: ``D(p)`` is the first foot crossing's distance and ``z_foot(p)``
# the foot ring's own carried altitude (column 5) interpolated along the
# crossed edge.  The direction is ``(v - p) / |v - p|``, which IS the
# ring's normal at ``p`` wherever the projection falls inside a segment
# and lies inside the corner's normal fan where it falls on a vertex.
# This is chosen over publishing a per-vertex ``d`` / ``z_foot`` on the
# ``bank_foot`` way because it needs NO new sidecar AND no patch-format
# change — and because the emitted foot ring is the boundary of a UNION
# (``emit/bank.py``: ``unary_union([cov.buffer(min_w), *pieces])``), so
# its vertices do not index-correspond to design-ring stations at all;
# a published list would have to re-derive the same nearest-point map
# the ray already inverts.  A ray that finds no foot crossing (a
# clipped or seam-straddling annulus) falls back to 09t's nearest-
# boundary value, so no vertex reverts to the harmonic squeeze.
#
# It is written into column 5 BEFORE the harmonic solve, and the vertex
# joins the Dirichlet set — so this is a metric interpolation for bank
# annuli ONLY and every other face is bit-identical (spec §13.2 H1).
#

#: A ``.poly`` ring edge is ON a ring of the patch ``.osm`` when its
#: midpoint lies within this many degrees of it (~0.11 m).  The vector
#: map snaps its nodes to a 1e-9 degree grid (``O4_Vector_Map``:
#: ``snap_to_grid(9)``, ~0.11 MILLImetre) and then welds what is still
#: inside ``Vector_Map.weld_spacing_m`` (§39 (i), owner RULINGS
#: 2026-09-13bu), so the two never differ by more than a few times that.
#: The old text here said 1e-7 degrees — 0.011 m, a hundred times the
#: real grid — and reading it is how the KCLT hairline class was thought
#: to be impossible.
BANK_RING_MATCH_TOLERANCE = 1.0e-6

#: The widest bank, in metres (converted per call: the degree scale
#: constant is defined further down this module).  It WAS the law key
#: ``emit.design.bank_max_width_m``; the key went with v2's bank pass
#: (RULINGS 2026-10-04c (3)) and this constant is now the only spelling.
BANK_MAX_WIDTH_M = 200.0


#: THE LOUD BAR (owner RULINGS 2026-09-13cp).  An airport that HAS a bank
#: foot and whose annulus comes out valued below this fraction of its own
#: candidate vertices is not a quiet no-op: it is the collapse the owner
#: read as a 20 m canyon.  The mesh step REFUSES with the counts.
#: ``O4_BANK_ANNULUS_BAR=warn`` downgrades it to a loud line for a
#: deliberate investigation (the ``O4_INTERP_ALT_LEAK`` precedent);
#: anything else (or unset) refuses.
BANK_ANNULUS_BAR_FRACTION = 0.10
BANK_ANNULUS_BAR_ENV = "O4_BANK_ANNULUS_BAR"


class BankAnnulusCollapse(Exception):
    """The bank annulus was not valued — the bank is not in the mesh."""


#: A patch way is PAVEMENT — a surface with a profile of its own that
#: the bank field must never overwrite (RULINGS 2026-09-09ad (a)) — when
#: it carries one of these tag keys.  Every design ring of a v2 patch
#: carries ``aeroway``; a groundside road ribbon carries ``highway``.
BANK_PAVEMENT_TAG_KEYS = ("aeroway", "highway")

#: How far from a levelled ROAD centreline a vertex still belongs to the
#: road, as a multiple of the sidecar's own ``lane_width_m``.  A road
#: ribbon is levelled ACROSS its width, so its shoulder vertices carry
#: the road's profile just as its centre does.
BANK_ROAD_HALF_WIDTHS = 1.0


def bank_pavement_lines(tile):
    """The PAVEMENT linework of the tile in the isotropic tile-relative
    frame, as ``(patch_lines, road_lines, road_half_width)``: every patch
    way tagged with a :data:`BANK_PAVEMENT_TAG_KEYS` key, every levelled
    ROAD centreline of the build's ``o4_levelled_roads.json`` sidecar, and
    the half-width a road ribbon is levelled across.  ``None`` when the
    linework cannot be read.

    The two are kept APART, and unbuffered, on purpose: the caller tests
    them with one ``dwithin`` query per tree.  Buffering the 20,907 HECA
    road centrelines and unioning the lot instead cost 79 s of the mesh
    step (142 s against a 63 s baseline, measured 2026-09-09) for a test
    two STRtree queries answer in under a second.

    THE LAW (RULINGS 2026-09-09ad (a)): a road crossing a bank keeps its
    OWN profile.  Its ramp is lawful and a transect across it measures the
    road, not the bank, so a pre-valued vertex ON pavement is left exactly
    as its own authority wrote it; every OTHER pre-valued vertex inside an
    annulus takes the bank field (ad (b)).  Errors leave the linework
    EMPTY, which is the conservative direction only for the road half of
    the test — so a failure to read the sidecar is reported loudly and the
    caller then declines to override any pre-valued vertex at all.
    """
    from shapely import geometry

    scalx = cos((tile.lat + 0.5) * pi / 180)
    lines = []
    for name in patch_paths_read(tile):
        layer = OSM.OSM_layer()
        try:
            layer.update_dicosm(name, input_tags=None, target_tags=None)
        except Exception:
            continue
        nodes = layer.dicosmn
        for wayid in layer.dicosmfirst["w"]:
            tags = layer.dicosmtags["w"].get(wayid, {})
            if not any(k in tags for k in BANK_PAVEMENT_TAG_KEYS):
                continue
            way = layer.dicosmw.get(wayid)
            if not way or len(way) < 2:
                continue
            try:
                pts = [((float(nodes[n][0]) - tile.lon) * scalx,
                        float(nodes[n][1]) - tile.lat) for n in way]
            except Exception:
                continue
            if len(pts) >= 2:
                lines.append(geometry.LineString(pts))
    roads = _levelled_road_lines(tile, scalx)
    if roads is None:
        return None
    (road_lines, road_half) = roads
    return (lines, road_lines, road_half)


def _levelled_road_lines(tile, scalx):
    """``(centrelines, half_width)``: the build's levelled ROAD
    centrelines in the isotropic frame and the half-width they are
    levelled across — ``([], 0.0)`` when the tile has no sidecar (a tile
    whose vector step wrote none has no levelled road either), ``None``
    when one exists but cannot be read."""
    import json
    from shapely import geometry

    path = FNAMES.levelled_roads_file(tile.build_dir, tile.lat, tile.lon)
    if not os.path.exists(path):
        return ([], 0.0)
    try:
        with open(path) as handle:
            payload = json.load(handle)
        half = (float(payload.get("lane_width_m", 0.0))
                * BANK_ROAD_HALF_WIDTHS / BANK_METRES_PER_DEGREE)
        out = []
        for way in payload.get("ways", ()):
            lats, lons = way.get("lat"), way.get("lon")
            if not lats or not lons or len(lats) < 2:
                continue
            out.append(geometry.LineString(
                [((float(x) - tile.lon) * scalx, float(y) - tile.lat)
                 for (y, x) in zip(lats, lons)]))
        return (out, half)
    except Exception as error:
        UI.lvprint(
            1, "WARNING: the levelled-road sidecar could not be read, so a "
               "road crossing a bank cannot be told from any other "
               "pre-valued vertex — the bank blend overrides NOTHING that "
               "already carries a value (RULINGS 2026-09-09ad):", str(error))
        return None


def pavement_shore_vertices(tile, vertices, water_valued):
    """The water-bit vertices that stand ON a patch PAVEMENT ring (#945).

    A patch pavement ring that borders water is the shoreline: its
    vertices are corners of the INTERP_ALT pavement triangles inside AND
    of the sea triangles of the seawall band outside (the band between
    the ring and the wall ``SEAWALL_OFFSET_M`` out is sea-owned by
    design).  RULINGS 2026-09-09z (3) — "only set pavement node
    elevations, then the DEM should grade into the water" — keeps such a
    vertex at the PAVEMENT's value: the drop to the water happens across
    the seawall band, never across the pavement.  Without this the
    per-vertex water datum levelled the ring to the sea: VMMC's
    apron-to-runway taxiway viaducts came out a ridge at the deck height
    on the centreline falling to 0.00 m at both paved edges.

    The test is GEOMETRIC — within :data:`BANK_RING_MATCH_TOLERANCE` of a
    patch PAVEMENT way (:func:`bank_pavement_lines`' aeroway / highway
    rings) — so it holds the ring's input nodes and the points the mesher
    inserted on its segments alike (those carry the segment's linear
    value in column 5; a split point a hair outside the coverage polygon
    never reaches ``patch_segment_split_values``).  A bank foot or any
    other marked ring is not pavement and keeps the water datum; the
    seawall stands ``SEAWALL_OFFSET_M`` out, far beyond the tolerance.
    Empty when the linework cannot be read.
    """
    import numpy as _np
    import shapely as _sh

    if not water_valued:
        return set()
    try:
        pavement = bank_pavement_lines(tile)
    except Exception as error:
        UI.lvprint(1, "WARNING: the pavement linework could not be read; "
                      "pavement ring vertices on the shore keep the water "
                      "datum:", str(error))
        return set()
    if not pavement or not pavement[0]:
        return set()
    scalx = cos((tile.lat + 0.5) * pi / 180)
    idx = _np.asarray(sorted(water_valued), dtype=_np.int64)
    points = _sh.points(vertices[6 * idx] * scalx, vertices[6 * idx + 1])
    hit, _ = _sh.STRtree(pavement[0]).query(
        points, predicate="dwithin", distance=BANK_RING_MATCH_TOLERANCE)
    return {int(idx[k]) for k in _np.unique(hit)}


def audit_bank_annulus(tile, vertices, triangles, blend):
    """THE LOUD BAR (owner RULINGS 2026-09-13cp): REFUSE when an airport
    that HAS a bank foot comes out with a collapsed annulus.

    The 1.0.329 defect was silent by construction — ``feet`` came back
    empty, :func:`bank_annulus_blend_values` returned ``{}`` on its
    ``not feet`` line, and the mesh built a 20 m canyon while every log
    line read normal.  So the check is stated on the two numbers that
    disagree: the tile carries ``bank_foot`` ways, and fewer than
    :data:`BANK_ANNULUS_BAR_FRACTION` of the vertices standing INSIDE the
    annulus were valued by the blend.  An empty annulus with feet present
    is the same failure with the denominator gone, and refuses too.

    Returns the ``(valued, candidates)`` pair it judged.  Never raises for
    a tile with no bank foot at all (a v1 or manual patch, or an airport
    whose rings are all immaterial).
    """
    stats = dict(BANK_RINGS_STATS)
    n_open = int(stats.get("foot_open", 0))
    n_closed = int(stats.get("foot_closed", 0))
    if not (n_open or n_closed):
        return (0, 0)
    try:
        annulus = bank_annulus_polygon(tile)
    except Exception:
        annulus = None
    valued = len(blend or {})
    candidates = 0
    if annulus is not None and not annulus.is_empty and triangles:
        import numpy as _np
        import shapely as _sh
        scalx = cos((tile.lat + 0.5) * pi / 180)
        touched = _np.unique(_np.asarray(sorted(triangles), dtype=_np.int64))
        candidates = int(_np.count_nonzero(_sh.contains_xy(
            annulus, vertices[6 * touched] * scalx,
            vertices[6 * touched + 1])))
    enough = (candidates > 0
              and valued >= BANK_ANNULUS_BAR_FRACTION * candidates)
    if enough:
        UI.vprint(
            1,
            f"   Bank annulus bar: {valued} of {candidates} annulus "
            f"vertex(es) valued ({n_closed} closed + {n_open} open "
            "bank_foot way(s)) — over the "
            f"{BANK_ANNULUS_BAR_FRACTION:.0%} floor (RULINGS 2026-09-13cp).")
        return (valued, candidates)
    message = (
        "THE BANK ANNULUS COLLAPSED (RULINGS 2026-09-13cp): the patch "
        f"carries {n_closed} closed and {n_open} open bank_foot way(s) "
        f"and {stats.get('design', 0)} design ring(s), yet only {valued} "
        f"of {candidates} annulus vertex(es) took the bank field "
        f"(floor {BANK_ANNULUS_BAR_FRACTION:.0%}). The bank is NOT in "
        "this mesh: the harmonic extension will interpolate the annulus "
        "from remote data (the 1.0.329 LEMD 20.7 m canyon). Refusing "
        "before the mesh is written; set "
        f"{BANK_ANNULUS_BAR_ENV}=warn to investigate deliberately.")
    if os.environ.get(BANK_ANNULUS_BAR_ENV, "") == "warn":
        UI.lvprint(1, "WARNING:", message)
        return (valued, candidates)
    UI.lvprint(0, "ERROR:", message)
    raise BankAnnulusCollapse(message)


#: BARE ``INTERP_ALT`` (attr 8) — a levelled ROAD RIBBON, a seawall band
#: or an OBJ8 patch object edge.  RULINGS 2026-09-13cp, THE INTERIM BELT:
#: R18-1b's own docstring promises "that is also what leaves a road ribbon
#: outside any patch byte-unchanged", and the LEMD canyon is that promise
#: broken INSIDE the coverage — ribbon nodes authored at 588-590 m were
#: FREE, so the harmonic extension moved them to 568.  A node the vector
#: map wrote a bare-INTERP_ALT edge on carries an authored altitude: it is
#: Dirichlet data, never an unknown.
def interp_alt_ribbon_vertex_indices(tile):
    """The 0-based vertex indices that are an endpoint of a ``.poly`` edge
    marked EXACTLY ``INTERP_ALT`` (8).  Empty set on any read failure (the
    conservative direction: the belt is a refinement, never a build
    stopper)."""
    bare = VECT.Vector_Map.dico_attributes["INTERP_ALT"]
    indices = set()
    try:
        for (a, b) in _poly_segments_marked(tile, bare).tolist():
            indices.add(a)
            indices.add(b)
    except Exception as error:
        UI.lvprint(
            1, "WARNING: could not read the bare-INTERP_ALT ribbon edges; "
               "road ribbon nodes stay in the free set (RULINGS "
               "2026-09-13cp):", str(error))
        return set()
    return indices


def bank_annulus_blend_values(tile, vertices, triangles, patch_valued,
                              water_valued=()):
    """``{vertex index: z}`` for every FREE vertex of ``triangles`` that
    lies inside a BANK ANNULUS — its altitude LINEAR IN PLAN DISTANCE
    between the design ring and the bank foot (the law above).

    ``water_valued`` is THE SHORE'S EXCLUSION (owner RULINGS 2026-09-09z
    (3)): the indices of vertices carrying a WATER bit — a corner of a
    water or sea triangle.  Water is a datum; the bank never lifts one,
    so such a vertex is not a candidate and is never written.  The patch
    sets pavement, and the DEM (with its bathymetry band) grades into the
    water on its own.

    Empty when the tile has no banked patch or no free vertex falls in an
    annulus; ``None`` (with one loud line) when the inputs cannot be read.
    Writes nothing.
    """
    if not triangles or not patch_valued:
        return {}
    import numpy as _np
    import shapely as _sh

    try:
        annulus = bank_annulus_polygon(tile)
        edges = _patch_ring_edges(tile)
        (feet, _design_r, open_foot_lines) = _bank_rings_from_patches(tile)
    except Exception as error:
        UI.lvprint(
            1, "WARNING: could not read the bank rings — the bank annulus "
               "keeps the graph-harmonic treatment (RULINGS 2026-09-09t):",
            str(error))
        return None
    if annulus is None or annulus.is_empty or not edges or not feet:
        return {}

    scalx = cos((tile.lat + 0.5) * pi / 180)
    tri = _np.asarray(sorted(triangles), dtype=_np.int64)
    touched = _np.unique(tri)
    mask = _np.zeros(int(touched.max()) + 1, dtype=bool)
    fixed = _np.asarray(sorted(patch_valued), dtype=_np.int64)
    mask[fixed[(fixed >= 0) & (fixed < mask.size)]] = True
    # THE CANDIDATE SET (RULINGS 2026-09-09ad (a)/(b)): every annulus
    # vertex, PRE-VALUED ONES INCLUDED.  Until 09ad the blend saw only the
    # free ones, so a graded_strip / coverage ring, a gap interior ring, a
    # seawall band or an INTERP_ALT seed standing inside a bank kept
    # whatever its own authority wrote and the bank ran into it.  A vertex
    # ON PAVEMENT (an aeroway/highway patch way, a levelled road ribbon)
    # is the ONE exception the ruling names — its ramp is lawful and a
    # transect there measures the road, not the bank — so it stays
    # pre-valued and is only reported.
    free = touched
    if len(water_valued):
        # THE SHORE (09z (3)): a vertex that carries a water bit is a
        # DATUM, not an annulus unknown — the blend drops it before it is
        # ever a candidate, so nothing the bank writes can lift water.
        wet = _np.zeros(int(touched.max()) + 1, dtype=bool)
        w_idx = _np.asarray(sorted(water_valued), dtype=_np.int64)
        wet[w_idx[(w_idx >= 0) & (w_idx < wet.size)]] = True
        free = free[~wet[free]]
        if free.size == 0:
            return {}
    fx = vertices[6 * free] * scalx
    fy = vertices[6 * free + 1]
    inside = _sh.contains_xy(annulus, fx, fy)
    free = free[inside]
    if free.size == 0:
        return {}
    fx, fy = fx[inside], fy[inside]
    pre_valued = _np.zeros(free.size, dtype=bool)
    in_mask = free < mask.size
    pre_valued[in_mask] = mask[free[in_mask]]
    try:
        pavement = bank_pavement_lines(tile)
    except Exception as error:
        pavement = None
        UI.lvprint(
            1, "WARNING: the bank blend could not read the pavement "
               "linework; nothing pre-valued is overridden (09ad):",
            str(error))
    if pavement is None:
        # The road half of the test is unreadable: overriding anything
        # pre-valued could overwrite a lawful road ramp, so override
        # NOTHING — 09ab's behaviour exactly.
        on_pavement = pre_valued.copy()
    else:
        (pave_lines, road_lines, road_half) = pavement
        on_pavement = _np.zeros(free.size, dtype=bool)
        cand = _np.flatnonzero(pre_valued)
        if cand.size:
            pts_pre = _sh.points(_np.stack([fx[cand], fy[cand]], axis=1))
            for (geoms, reach) in ((pave_lines, BANK_RING_MATCH_TOLERANCE),
                                   (road_lines, road_half)):
                if not geoms or reach <= 0.0:
                    continue
                hit, _ = _sh.STRtree(geoms).query(
                    pts_pre, predicate="dwithin", distance=reach)
                on_pavement[cand[_np.unique(hit)]] = True

    # The ``.poly``'s own ring edges, in the same frame, carrying z at
    # both ends: the only place the AUTHORED altitudes exist here.
    ends = _np.asarray(edges, dtype=_np.int64)
    ax = vertices[6 * ends[:, 0]] * scalx
    ay = vertices[6 * ends[:, 0] + 1]
    bx = vertices[6 * ends[:, 1]] * scalx
    by = vertices[6 * ends[:, 1] + 1]
    keep = (ax != bx) | (ay != by)
    ends, ax, ay, bx, by = ends[keep], ax[keep], ay[keep], bx[keep], by[keep]
    if not ends.size:
        return {}
    segments = _sh.linestrings(_np.stack(
        [_np.stack([ax, ay], axis=1), _np.stack([bx, by], axis=1)], axis=1))
    # The ANNULUS BOUNDARY is exactly the foot linework plus the design
    # coverage's OUTER boundary.  So: a ring edge on the annulus boundary
    # AND on a foot ring is an OUTER segment; on the annulus boundary and
    # NOT on a foot ring it is an INNER one.  An edge strictly inside the
    # design coverage (a face-to-face rim) is neither, and must not be:
    # the inner end of a bank ray is the coverage's outer boundary.
    # RULINGS 2026-09-13cp: an OPEN foot chain (a ring split at a tile
    # seam) is foot LINEWORK too — it bounds no region, so it is not in
    # the annulus polygon, but a ``.poly`` edge lying on it IS an OUTER
    # segment and carries the foot's own z.
    foot_lines = _sh.union_all([_sh.boundary(p) for p in feet]
                               + list(open_foot_lines))
    mids = _sh.points(_np.stack([(ax + bx) / 2.0, (ay + by) / 2.0], axis=1))
    on_foot = _sh.distance(mids, foot_lines) <= BANK_RING_MATCH_TOLERANCE
    ann_bnd = _sh.boundary(annulus)
    on_annulus = _sh.distance(mids, ann_bnd) <= BANK_RING_MATCH_TOLERANCE
    outer_idx = _np.flatnonzero(on_foot)
    inner_idx = _np.flatnonzero(on_annulus & ~on_foot)
    if not outer_idx.size or not inner_idx.size:
        return {}
    points = _sh.points(_np.stack([fx, fy], axis=1))
    out = {}
    tree_in = _sh.STRtree(segments[inner_idx])
    tree_out = _sh.STRtree(segments[outer_idx])
    near_in = tree_in.nearest(points)
    near_out = tree_out.nearest(points)
    seg_in = segments[inner_idx[near_in]]
    seg_out = segments[outer_idx[near_out]]
    d_in = _sh.distance(points, seg_in)
    d_out = _sh.distance(points, seg_out)
    z_in = _segment_z_at(seg_in, points, ends[inner_idx[near_in]], vertices)
    z_out = _segment_z_at(seg_out, points, ends[outer_idx[near_out]], vertices)

    # THE FIELD'S OWN DATUM IS NEVER OVERWRITTEN.  A pre-valued vertex ON
    # the annulus boundary — the design ring the ray starts from, the foot
    # ring it ends on — IS an end of the interpolation, and the ruling's
    # override is for what stands INSIDE an annulus.  MEASURED (HECA
    # 2026-09-09, this round's first arm): without this a FOOT vertex
    # carrying 92.01 m took the field of a ring station whose own ray runs
    # 78 m to a different foot and was dragged to 82.88 — 9.13 m off its
    # own ring, the worst of 14 moves over 3 m.
    boundary_datum = ((d_in <= BANK_RING_MATCH_TOLERANCE)
                      | (d_out <= BANK_RING_MATCH_TOLERANCE))
    writable = ~pre_valued | ~(on_pavement | boundary_datum)

    # ``p``: the NEAREST RING POINT, and the outward ray through it.
    ring_pt = _sh.line_interpolate_point(
        seg_in, _sh.line_locate_point(seg_in, points))
    pxy = _sh.get_coordinates(ring_pt)
    px, py = pxy[:, 0], pxy[:, 1]
    away_x, away_y = fx - px, fy - py
    norm = _np.hypot(away_x, away_y)
    on_ring = norm <= 0.0
    # THE RAY IS THE RING STATION'S OWN OUTWARD NORMAL, not the direction
    # to the vertex: ``D(p)`` and ``z_foot(p)`` are properties of ``p``
    # alone (09ab, "the daylight ray's"), so every vertex a station
    # carries — a corner fan included — shares ONE ratio denominator and
    # the field stays continuous across the fan.  Measured on the HECA
    # tile (transect 1, lon 31.3819142): taking ``(v - p)`` instead lets
    # a grazing direction in a corner fan run far before it meets a foot,
    # and the mid-bank grade read 0.153 where the ring-to-foot slope is
    # 0.290; with the station's own normal the same stretch reads
    # 0.269-0.288, the ruled value.
    ei = ends[inner_idx[near_in]]
    ex = vertices[6 * ei[:, 1]] * scalx - vertices[6 * ei[:, 0]] * scalx
    ey = vertices[6 * ei[:, 1] + 1] - vertices[6 * ei[:, 0] + 1]
    elen = _np.hypot(ex, ey)
    elen = _np.where(elen > 0.0, elen, 1.0)
    ux, uy = -ey / elen, ex / elen
    outward = (ux * away_x + uy * away_y) < 0.0
    ux = _np.where(outward, -ux, ux)
    uy = _np.where(outward, -uy, uy)
    # 09ad (c): the normal is traced BOTH ways — outward, then reflected,
    # then along the corner fan's own direction — before a vertex is left
    # to 09t's nearest-boundary value.
    wx = _np.where(norm > 0.0, away_x / _np.where(norm > 0.0, norm, 1.0), ux)
    wy = _np.where(norm > 0.0, away_y / _np.where(norm > 0.0, norm, 1.0), uy)
    d_foot, z_foot = _bank_foot_along_normal(
        px, py, ux, uy, tree_out, outer_idx,
        ax, ay, bx, by, ends, vertices,
        alt_dirs=((-ux, -uy), (wx, wy)))

    # THE FIELD (09ab): one ray, both ends.  Where the ray finds no foot
    # crossing (a clipped or seam-straddling annulus) 09t's nearest-
    # boundary value stands in, so no vertex reverts to the harmonic
    # extension.
    total = d_in + d_out
    ray = (_np.isfinite(z_foot) & _np.isfinite(z_in) & (d_foot > 0.0)
           & ~on_ring)
    frac_ray = _np.clip(d_in / _np.where(d_foot > 0.0, d_foot, 1.0), 0.0, 1.0)
    z_ray = z_in + (z_foot - z_in) * frac_ray
    z_old = z_in + (z_out - z_in) * _np.where(total > 0.0, d_in / _np.where(
        total > 0.0, total, 1.0), 0.0)
    z = _np.where(ray, z_ray, z_old)
    good = _np.isfinite(z_in) & (ray | (_np.isfinite(z_out) & (total > 0.0)))
    write = good & writable
    BANK_BLEND_STATS.clear()
    BANK_BLEND_STATS["ray"] = int(_np.count_nonzero(ray & write))
    BANK_BLEND_STATS["fallback"] = int(_np.count_nonzero(~ray & write))
    BANK_BLEND_STATS["free"] = int(_np.count_nonzero(write & ~pre_valued))
    BANK_BLEND_STATS["pre_valued_taken"] = int(
        _np.count_nonzero(write & pre_valued))
    BANK_BLEND_STATS["pavement_kept"] = int(
        _np.count_nonzero(pre_valued & on_pavement))
    BANK_BLEND_STATS["boundary_datum_kept"] = int(
        _np.count_nonzero(pre_valued & boundary_datum & ~on_pavement))
    moved = _np.abs(z - vertices[6 * free + 5])
    BANK_BLEND_STATS["pre_valued_max_move_m"] = float(
        moved[write & pre_valued].max()) if BANK_BLEND_STATS[
            "pre_valued_taken"] else 0.0
    for k in _np.flatnonzero(write).tolist():
        out[int(free[k])] = float(z[k])
    dump_path = os.environ.get("O4_BANK_BLEND_DUMP", "")
    if dump_path:
        _bank_blend_dump(
            dump_path, tile, vertices, scalx, annulus, touched, mask,
            free, fx, fy, d_in, d_out, d_foot, z_in, z_out, z_foot, z,
            ray, good, pre_valued, on_pavement, write)
    return out


#: The per-vertex provenance dump of the last bank blend, written when
#: ``O4_BANK_BLEND_DUMP`` names a path (round 5's attribution instrument,
#: RULINGS 2026-09-09ad).  A CSV over the WHOLE annulus, not only the
#: vertices the blend wrote: ``ray`` / ``fallback`` are the two field
#: paths, ``patch_valued`` a vertex the blend SKIPS because something
#: already valued it (a ring endpoint, a mesher-inserted vertex on a ring
#: segment), ``outside_tris`` a vertex inside the annulus whose triangles
#: are not in the INTERP_ALT-inside-coverage set the blend is handed at
#: all (a levelled road ribbon / seawall band clipped by R18-1c), and
#: ``nogood`` one the field could not value.  It writes NOTHING into the
#: mesh; it exists so "which path valued this vertex" is a measurement.
def _bank_blend_dump(path, tile, vertices, scalx, annulus, touched, mask,
                     free, fx, fy, d_in, d_out, d_foot, z_in, z_out, z_foot,
                     z, ray, good, pre_valued, on_pavement, write):
    import numpy as _np
    import shapely as _sh

    rows = []
    for k in range(free.size):
        if not good[k]:
            kind = "nogood"
        elif not write[k]:
            kind = "pavement_kept"
        else:
            kind = ("ray" if ray[k] else "fallback") + (
                "_pre_valued" if pre_valued[k] else "")
        rows.append((int(free[k]), kind, float(fx[k]), float(fy[k]),
                     float(d_in[k]), float(d_out[k]), float(d_foot[k]),
                     float(z_in[k]), float(z_out[k]), float(z_foot[k]),
                     float(z[k]), float(vertices[6 * free[k] + 5])))
    # Everything else standing inside the annulus, by why the blend
    # never wrote it.
    n_vertices = len(vertices) // 6
    all_idx = _np.arange(n_vertices, dtype=_np.int64)
    ax = vertices[6 * all_idx] * scalx
    ay = vertices[6 * all_idx + 1]
    in_ann = _np.flatnonzero(_sh.contains_xy(annulus, ax, ay))
    seen = set(free.tolist())
    in_tris = _np.zeros(n_vertices, dtype=bool)
    in_tris[touched] = True
    for i in in_ann.tolist():
        if i in seen:
            continue
        kind = "outside_tris" if not in_tris[i] else "unseen"
        rows.append((i, kind, float(ax[i]), float(ay[i]),
                     _np.nan, _np.nan, _np.nan, _np.nan, _np.nan, _np.nan,
                     _np.nan, float(vertices[6 * i + 5])))
    with open(path, "w", newline="\n") as handle:
        handle.write("index,kind,lon,lat,d_in_m,d_out_m,d_foot_m,"
                     "z_in,z_out,z_foot,z_field,z_current\n")
        for (i, kind, x, y, di, do, df, zi, zo, zf, zz, zc) in rows:
            handle.write(
                "%d,%s,%.9f,%.9f,%.4f,%.4f,%.4f,%.4f,%.4f,%.4f,%.4f,%.4f\n"
                % (i, kind, x / scalx + tile.lon, y + tile.lat,
                   di * BANK_METRES_PER_DEGREE, do * BANK_METRES_PER_DEGREE,
                   df * BANK_METRES_PER_DEGREE, zi, zo, zf, zz, zc))
    UI.vprint(1, f"   Bank annulus: per-vertex provenance dumped to {path} "
                 f"({len(rows)} row(s)).")


#: How the last :func:`bank_annulus_blend_values` valued its vertices:
#: ``ray`` took their ring station's own daylight ray, ``fallback`` the
#: nearest-boundary value where that ray met no foot.  A report figure.
BANK_BLEND_STATS = {}


#: How far out along a ring normal the foot is looked for, in metres.
#: :data:`BANK_MAX_WIDTH_M` is 200 m; twice that leaves room for a
#: normal that leaves its own station obliquely at a corner.
BANK_RAY_MAX_M = 400.0

#: Metres per degree of latitude — the isotropic frame's unit (the same
#: figure the tile's own extent report uses).
BANK_METRES_PER_DEGREE = 111120.0


def _bank_foot_along_normal(px, py, ux, uy, tree_out, outer_idx,
                            ax, ay, bx, by, ends, vertices, alt_dirs=()):
    """``(D, z_foot)`` per ring point: the plan distance to the FIRST foot
    crossing of the outward ray ``p + s*u`` and the foot ring's own
    carried altitude (column 5) interpolated along the crossed edge
    (RULINGS 2026-09-09ab).  ``D`` is 0 and ``z_foot`` NaN for a ray that
    crosses no foot within :data:`BANK_RAY_MAX_M`.

    ``alt_dirs`` (RULINGS 2026-09-09ad (c)) is a sequence of ``(vx, vy)``
    unit-direction arrays TRIED IN ORDER for the rows the outward normal
    missed — the ring's own normal REFLECTED (``-u``, for a station whose
    outward sense the annulus disagrees with) and then the corner fan's
    own direction — before the caller falls back to 09t's nearest-boundary
    value.  A row keeps the FIRST direction that finds a foot; a row every
    direction misses is unchanged, so the fallback still stands behind it.

    All arrays are in the isotropic tile-relative frame ``(x * cos(lat),
    y)``; ``ax``..``by`` are the ring-edge endpoints of that frame and
    ``outer_idx`` indexes them (and ``ends``) for the FOOT edges alone.
    """
    import numpy as _np

    dist, zfoot = _bank_foot_ray_cast(
        px, py, ux, uy, tree_out, outer_idx, ax, ay, bx, by, ends, vertices)
    for (vx, vy) in alt_dirs:
        miss = _np.flatnonzero((dist <= 0.0) | ~_np.isfinite(zfoot))
        if not miss.size:
            break
        d2, z2 = _bank_foot_ray_cast(
            px[miss], py[miss], _np.asarray(vx)[miss], _np.asarray(vy)[miss],
            tree_out, outer_idx, ax, ay, bx, by, ends, vertices)
        got = (d2 > 0.0) & _np.isfinite(z2)
        dist[miss[got]] = d2[got]
        zfoot[miss[got]] = z2[got]
    return (dist, zfoot)


def _bank_foot_ray_cast(px, py, ux, uy, tree_out, outer_idx,
                        ax, ay, bx, by, ends, vertices):
    """One cast of :func:`_bank_foot_along_normal`, in ONE direction."""
    import numpy as _np
    import shapely as _sh

    n = px.size
    dist = _np.zeros(n)
    zfoot = _np.full(n, _np.nan)
    reach = BANK_RAY_MAX_M / BANK_METRES_PER_DEGREE
    rays = _sh.linestrings(_np.stack([
        _np.stack([px, py], axis=1),
        _np.stack([px + reach * ux, py + reach * uy], axis=1)], axis=1))
    hit_ray, hit_seg = tree_out.query(rays, predicate="intersects")
    if not hit_ray.size:
        return (dist, zfoot)
    seg = outer_idx[hit_seg]
    # ray p + s*u  vs  segment a + t*(b - a), solved exactly: the tree's
    # own ``intersects`` already discarded everything else.
    sx, sy = bx[seg] - ax[seg], by[seg] - ay[seg]
    rx, ry = ux[hit_ray], uy[hit_ray]
    cross = rx * sy - ry * sx
    ok = cross != 0.0
    denom = _np.where(ok, cross, 1.0)
    qx, qy = ax[seg] - px[hit_ray], ay[seg] - py[hit_ray]
    s_ray = (qx * sy - qy * sx) / denom
    t_seg = (qx * ry - qy * rx) / denom
    ok &= (s_ray > 0.0) & (t_seg >= 0.0) & (t_seg <= 1.0)
    za = vertices[6 * ends[seg, 0] + 5]
    zb = vertices[6 * ends[seg, 1] + 5]
    z_hit = za + (zb - za) * t_seg
    ok &= _np.isfinite(z_hit)
    if not ok.any():
        return (dist, zfoot)
    s_ray = _np.where(ok, s_ray, _np.inf)
    order = _np.lexsort((s_ray, hit_ray))
    rows, first = _np.unique(hit_ray[order], return_index=True)
    take = order[first]
    keep = _np.isfinite(s_ray[take])
    rows, take = rows[keep], take[keep]
    dist[rows] = s_ray[take]
    zfoot[rows] = z_hit[take]
    return (dist, zfoot)


def _segment_z_at(segments, points, ends, vertices):
    """The ring's own altitude at each point's projection onto its
    segment: the linear interpolation of the segment's two endpoints'
    carried altitudes (column 5), which is what a constrained edge
    means."""
    import numpy as _np
    import shapely as _sh

    length = _sh.length(segments)
    where = _sh.line_locate_point(segments, points)
    t = _np.where(length > 0.0, where / _np.where(length > 0.0, length, 1.0),
                  0.0)
    t = _np.clip(t, 0.0, 1.0)
    za = vertices[6 * ends[:, 0] + 5]
    zb = vertices[6 * ends[:, 1] + 5]
    return za + t * (zb - za)


# ── R18-1c — THE PATCH VALUE STOPS AT THE PATCH ────────────────────────
# (owner sim read 2026-08-28, +60-136 / CYXY;
#  docs/specs/cyxy-interp-alt-flood-leak-spec.md.  NOTE: that spec names
#  a Triangle4XP PLAGUE LEAK as the cause; the measurement below refuted
#  it and re-attributed the tile to this law.  The re-attribution is
#  recorded in the lane/cyxyleak commits and is OWED A FABLE RULING
#  before it merges — the audit that produced it is
#  ``tools/mesh_region_tris.py --interp-alt-audit``, which reproduces
#  every number in one second from the shipped artifacts.)
#
# THE DEFECT the owner saw at Whitehorse: "terrain not following the
# natural plateau edge — extends out too far into the town, then drops
# steeply, then rises again".  Measured against the tile's own
# ``Data+60-136.alt``: +57.9 / +58.1 / -38.1 / -60.8 m at four probes in
# and around the town.
#
# THE MECHANISM, measured interventionally (one mesh replay with the
# block below disabled: the same four probes moved to +22.1 / +15.7 /
# -11.3 / +4.8, i.e. R18-1b owns 36-65 m of every one of them).  It is
# NOT a Triangle4XP plague leak: every one of the 22,923 bit-8 triangles
# of that mesh lies inside the ``.poly``'s OWN bit-8 arrangement, and all
# 578 INTERP_ALT seeds sit in bounded faces of it — the mesh is exactly
# what the vector map asked for.  What leaked is THIS law's DIRICHLET
# DOMAIN.  ``interpolate_free_interior_altitudes`` solves ONE harmonic
# system over the whole attr==8 sub-mesh, and that sub-mesh is not the
# patch: ``include_roads`` encodes the banked road network with the very
# same INTERP_ALT marker, so wherever a levelled road TOUCHES the patch
# coverage the two become one connected component and the patch's ring
# altitudes are extended down it.  At CYXY that component spans 10.2 km
# against a patch coverage of 1.4 x 3.1 km (1.94 km^2); 4,815 free
# vertices took the extension, most of them streets in Whitehorse
# hundreds of metres to kilometres from any pavement.  (The 1,939 that
# "kept their own value" are the road ribbons that happen NOT to touch
# it — which is exactly the invariant R18-1b's own docstring claims for
# every road ribbon, and gets only where the roads are disconnected.)
# The east and south edges of the leak are the Yukon river: a road
# BRIDGE over water comes back WATER|INTERP_ALT (attr 9), which this law
# already excludes, so the component is cut at every crossing.
#
# THE LAW is R18-1b's own words, honoured: a free interior vertex takes
# the altitude "its FACE's patch-valued vertices imply" — a patch face,
# not whatever the road network is welded to.  The domain is therefore
# the PATCH COVERAGE: the union of the closed patch rings
# (``PATCH_RING_MARKER``), which is ``include_patches``' own
# ``patches_area``, recovered here from the input ``.poly`` so no new
# artifact crosses the step boundary.  Road-cut sub-cells INSIDE the
# coverage stay in scope (that is R18-1, and it is why the filter is on
# the triangle rather than on the marker); road ribbons outside it keep
# the levelled altitude they were encoded with.
#
# THE DETECTOR (spec item 3) is ``audit_interp_alt_extent``: every vertex
# the solve MOVED must lie in the coverage.  It is checked against what
# actually moved, so it stays a real check rather than a restatement of
# the filter — it fires loudly on the pre-fix code at +60-136 (3,000+
# moved vertices outside coverage, a 10.2 km span) and is quiet after.
# ``O4_INTERP_ALT_LEAK=warn`` downgrades the refusal to a loud line for
# a deliberate investigation; anything else (or unset) refuses.
INTERP_ALT_LEAK_ENV = "O4_INTERP_ALT_LEAK"


class InterpAltLeak(Exception):
    """The patch altitude authority reached outside the patch coverage."""


def patch_coverage_polygon(tile):
    """The union of the tile's PATCH RINGS, in TILE-RELATIVE coordinates.

    The rings are the ``PATCH_RING_MARKER`` segments of the input
    ``.poly`` — the exact marker ``include_patches`` stamps on a closed
    patch way and nothing else wears — polygonized into the faces of
    their own arrangement and unioned, less the faces in an uncovered
    hole's void (``O4_Patch_Voids``: the hole ring is constrained, its
    void keeps the DEM).  That reconstructs
    ``include_patches``' ``patches_area`` from the artifact the mesh step
    already reads, rather than inventing a second construction of it or a
    new file across the step boundary (the ONE BAND CONSTRUCTION
    discipline).

    Returns ``(polygon, prepared_polygon)``, an EMPTY polygon when the
    tile has no patch rings at all (a legitimate outcome — a tile with no
    patch has no patch value to extend), or ``None`` when the inputs
    cannot be read, which disables the interpolation entirely rather than
    silently falling back to the unscoped domain that leaks.
    """
    try:
        from shapely import geometry, ops
        from shapely.prepared import prep

        table = TRI_IO.read_node_text(FNAMES.input_node_file(tile))
        nodes = dict(zip(table.ids.tolist(),
                         map(tuple, table.xy.tolist())))
        rings = [
            geometry.LineString([nodes[a + 1], nodes[b + 1]])
            for (a, b) in _patch_ring_edges(tile)
        ]
        if not rings:
            return (geometry.Polygon(), None)
        # An uncovered hole ring is a patch ring too, but the cells of its
        # void are not coverage: the vector step recorded them
        # (O4_Patch_Voids; no sidecar = no void, or a pre-void .poly
        # whose holes were seeded and so ARE its coverage).
        cells = PATCH_VOIDS.drop_void_cells(
            ops.polygonize(ops.unary_union(rings)),
            PATCH_VOIDS.read(FNAMES.input_poly_file(tile)))
        coverage = ops.unary_union(cells)
        if coverage.is_empty:
            return (coverage, None)
        return (coverage, prep(coverage))
    except Exception as error:
        UI.lvprint(
            1,
            "WARNING: could not rebuild the PATCH COVERAGE from the vector "
            "inputs — the free-interior interpolation (R18-1b) is disabled "
            "for this tile and interior vertices keep the DEM:", str(error))
        return None


def triangles_inside_coverage(vertices, triangles, covered):
    """The subset of ``triangles`` that lie WHOLLY in the patch coverage.

    One rule, on the triangle rather than on any marker: a road-cut
    sub-cell inside a patch face is IN (R18-1), and a road ribbon that
    merely touches the ring from outside is OUT.  ``vertices`` is the
    flat 6-per-vertex array, in the tile-relative frame the ``.poly``
    also uses.

    ALL THREE vertices must be covered, not the centroid: a centroid
    test admits a triangle that straddles the ring, and its outside
    vertex is then a free vertex the solve moves — measured at +60-136,
    85 of 2,005 moved vertices landed outside the coverage over a 3.0 km
    span, and the detector below (rightly) refused.  ``covers`` rather
    than ``contains`` so a vertex ON a ring — every patch-valued vertex
    is one — counts as inside.
    """
    from shapely.geometry import Point

    kept = []
    seen = {}
    for (v1, v2, v3) in triangles:
        for v in (v1, v2, v3):
            if v not in seen:
                seen[v] = covered.covers(
                    Point(vertices[6 * v], vertices[6 * v + 1]))
        if seen[v1] and seen[v2] and seen[v3]:
            kept.append((v1, v2, v3))
    return kept


def audit_interp_alt_extent(tile, vertices, changed_indices, coverage,
                            covered):
    """REFUSE if the interpolation moved a vertex outside patch coverage.

    The second leak of this class (the first was VMMC's SEA|INTERP_ALT
    crossing, which got a marker fix and no detector).  Checked against
    the vertices the solve actually MOVED — not against the triangle set
    it was handed — so a future widening of the domain, by any route,
    fails here instead of shipping 500 m of bench into a town.
    """
    if changed_indices is None or coverage is None or coverage.is_empty:
        return 0
    from shapely.geometry import Point

    outside = []
    for index in changed_indices:
        index = int(index)
        point = Point(vertices[6 * index], vertices[6 * index + 1])
        if not covered.covers(point):
            outside.append((index, point.x, point.y))
    if not outside:
        return 0
    lons = [p[1] for p in outside]
    lats = [p[2] for p in outside]
    span_km = max(
        (max(lons) - min(lons)) * 111120 * cos(tile.lat * pi / 180),
        (max(lats) - min(lats)) * 111120) / 1000.0
    message = (
        "INTERP_ALT LEAK at {:+03d}{:+04d}: the patch-value interpolation "
        "(R18-1b) moved {} vertex(es) OUTSIDE the patch coverage "
        "({:.3f} km^2), over a {:.1f} km span — lon {:.6f}..{:.6f} lat "
        "{:.6f}..{:.6f} (tile-relative). The patch altitude authority "
        "stops at the patch: a vertex out here belongs to a levelled road "
        "ribbon or a seawall band and keeps its own value. First ones: "
        "{}".format(
            tile.lat, tile.lon, len(outside),
            coverage.area * (111120 ** 2) * cos(tile.lat * pi / 180) / 1e6,
            span_km, min(lons), max(lons), min(lats), max(lats),
            ", ".join("#{} at ({:.6f}, {:.6f})".format(
                i, x + tile.lon, y + tile.lat) for (i, x, y) in outside[:3])))
    if os.environ.get(INTERP_ALT_LEAK_ENV, "").strip().lower() == "warn":
        UI.lvprint(0, "WARNING:", message)
        return len(outside)
    raise InterpAltLeak(message)


################################################################################
def post_process_nodes_altitudes(tile):
    dico_attributes = VECT.Vector_Map.dico_attributes
    UI.vprint(1, "-> Loading of the mesh computed by Triangle4XP.")
    nodes = TRI_BIN.read_node(FNAMES.output_node_file(tile))
    nbr_pt = nodes.n_vertices
    vertices = numpy.ascontiguousarray(nodes.values[:, :6]).ravel()
    # #2358: first of all, so every authority below keeps its say
    ROCK_MESH.report(ROCK_MESH.apply_heights(
        FNAMES.rock_heights_file(tile), tile, vertices))
    UI.vprint(1, "-> Post processing of altitudes according to vector data")
    water_bits = (
        VECT.Vector_Map.dico_attributes["WATER"]
        | VECT.Vector_Map.dico_attributes["SEA"]
        | VECT.Vector_Map.dico_attributes["SEA_EQUIV"]
    )
    # The .ele attribute column is REAL (see read_triangle_attribute): a
    # non-integral one is a degenerate triangle -- dummy attribute, no
    # post-treatment, counted for the one loud line below.  A dummy (0)
    # triangle needs no post-treatment either.
    elements = TRI_BIN.read_ele(FNAMES.output_ele_file(tile))
    corners = elements.triangles - 1
    (attrs, integral) = TRI_IO.triangle_attributes(
        elements.attributes[:, 0], dico_attributes["DUMMY"])
    # THE MESH'S SEA STAYS IN THE COASTLINE'S SEA (lflood, +53+009): a
    # seed region that leaked onto land is refused here, before anything
    # is levelled to sea or written (O4_Sea_Leak_Guard).
    SEA_LEAK.audit_sea_extent(
        tile, vertices.reshape(-1, 6)[:, :2], corners[integral],
        attrs[integral])
    degenerate = numpy.flatnonzero(~integral)
    degenerate_attr_nbr = len(degenerate)
    degenerate_attr_sample = [
        (int(i) + 1, repr(float(elements.attributes[i, 0])), int(corners[i, 0]))
        for i in degenerate[:3]
    ]
    # WATER IS A DATUM — THE WATER BIT OUTRANKS THE SEED (owner
    # RULINGS 2026-09-09m, mechanism 09o (3)).  This test used to be
    # ``attr >= INTERP_ALT`` FIRST, so any water triangle an
    # INTERP_ALT seed reached was exempt from sea levelling, copied
    # the DEM (:968-970) and kept whatever the DEM had there.  At
    # OTHH that is 2,180 SEA|INTERP_ALT triangles over 13.7 km2 of
    # water, 1,692 of them carrying a 3.962 m step one triangle wide
    # — the canal sawtooth and the "water lifted to terrain level"
    # the owner read.  Water is a datum: a triangle carrying ANY
    # water bit takes sea/water levelling regardless of the seed.
    #
    # THIS DOES NOT TOUCH PAVEMENT.  ``PATCH_RING_MARKER``
    # (O4_Vector_Map:76) puts all four bits on the closed patch RING
    # so the flood STOPS at the pavement boundary and the interior
    # keeps bit 8 ALONE — segment marks never become triangle
    # attributes.  What this reclassifies is exactly what the ring
    # failed to fence: open water a seed reached.  The seawall
    # (O4_Vector_Map:105-125) stays marker-8-only by design; its
    # 0.5 m foreshore band is SEA-owned and now levels as the wall
    # law says it should instead of freezing at the DEM.
    #
    # Each class keeps the file order of its triangles, so every set below
    # is built in the order the per-line loop built it (the smoothing
    # loops below iterate them).
    treated = integral & (attrs != dico_attributes["DUMMY"])
    is_interp = (treated & ((attrs & water_bits) == 0)
                 & (attrs >= dico_attributes["INTERP_ALT"]))
    # Mapped inland water WINS over coastline sea (see
    # O4_Mask_Utils.water_type_is_inland): a WATER|SEA triangle keeps the
    # inland smoothing below, so a lagoon behind cut polygon rings holds
    # its own level instead of being flattened to sea zero.
    is_sea = (treated & ~is_interp & ((attrs & dico_attributes["SEA"]) != 0)
              & ((attrs & dico_attributes["WATER"]) == 0))
    is_water = (treated & ~is_interp & ~is_sea
                & ((attrs & (dico_attributes["WATER"]
                             | dico_attributes["SEA_EQUIV"])) != 0))
    interp_alt_tris = set(map(tuple, corners[is_interp].tolist()))
    # R18-1b: the vector-authored patch/road regions alone (attribute
    # EXACTLY INTERP_ALT), which are what the free-interior
    # interpolation governs — see its note above.
    _interp_alt_only_tris = list(map(tuple, corners[
        is_interp & (attrs == dico_attributes["INTERP_ALT"])].tolist()))
    sea_tris = set(map(tuple, corners[is_sea].tolist()))
    water_tris = set(map(tuple, corners[is_water].tolist()))
    # THE SHORE'S DATUM SET (owner RULINGS 2026-09-09z (3)): every vertex
    # that carries a water bit, i.e. every corner of a water or sea
    # triangle.  09o (3) made the water bit outrank the seed per TRIANGLE;
    # this is the same law per VERTEX, and it is where "some water being
    # lifted up to terrain level" survived that fix — a shore vertex
    # SHARED with an INTERP_ALT triangle is levelled here and was then
    # overwritten by the column-5 copy at the end of this function.
    water_valued = {v for tri in water_tris for v in tri}
    water_valued |= {v for tri in sea_tris for v in tri}
    # #2077 round 2 R2: the terrain composites' planes and fills never
    # move water -- its vertices are levelled from the raster without them;
    # round 3 R2': the land takes back what the dry .alt kept off it
    import auto_patch.terrain_cut_stage as TERRAIN_CUT
    TERRAIN_CUT.unfill_water(tile, vertices, water_valued)
    TERRAIN_CUT.refill_land(tile, vertices, water_valued)
    if degenerate_attr_nbr:
        UI.lvprint(
            1,
            "WARNING:",
            degenerate_attr_nbr,
            "triangle(s) came back from Triangle4XP with a non-integral",
            "attribute, i.e. degenerate; they are left untreated (dummy",
            "attribute). First ones:",
            ", ".join(
                "#{} attr={} at ({:.9f}, {:.9f})".format(
                    tri_idx,
                    attr_text,
                    vertices[6 * v1] + tile.lon,
                    vertices[6 * v1 + 1] + tile.lat,
                )
                for (tri_idx, attr_text, v1) in degenerate_attr_sample
            ),
        )
    # The two smoothing passes update altitudes one at a time, in the
    # sets' order: on a list of the same floats, several times faster
    # than numpy element reads and writes (#1264), written back after.
    altitudes = vertices[2::6].tolist()
    if tile.water_smoothing:
        UI.vprint(1, "   Smoothing inland water.")
        for j in range(tile.water_smoothing):
            for v1, v2, v3 in water_tris:
                zmean = (altitudes[v1] + altitudes[v2] + altitudes[v3]) / 3
                altitudes[v1] = zmean
                altitudes[v2] = zmean
                altitudes[v3] = zmean
    UI.vprint(1, "   Smoothing of sea water.")
    for v1, v2, v3 in sea_tris:
        if tile.sea_smoothing_mode == "zero":
            altitudes[v1] = 0
            altitudes[v2] = 0
            altitudes[v3] = 0
        elif tile.sea_smoothing_mode == "mean":
            zmean = (altitudes[v1] + altitudes[v2] + altitudes[v3]) / 3
            altitudes[v1] = zmean
            altitudes[v2] = zmean
            altitudes[v3] = zmean
        else:
            altitudes[v1] = max(altitudes[v1], 0)
            altitudes[v2] = max(altitudes[v2], 0)
            altitudes[v3] = max(altitudes[v3], 0)
    vertices[2::6] = altitudes
    UI.vprint(1, "   Treatment of airports, roads and patches.")
    # R18-1b: give every FREE INTERIOR vertex of an INTERP_ALT face the
    # value its face's PATCH-VALUED vertices imply, BEFORE the
    # assignment below copies column 5 into the altitude.  Scoped to the
    # triangles whose attribute is EXACTLY ``INTERP_ALT`` — the
    # vector-authored patch and road regions.  The apt.dat RUNWAY /
    # TAXIWAY / APRON / HANGAR regions (attributes 16/32/64/128, which
    # also satisfy the ``>= INTERP_ALT`` test above) are deliberately
    # left alone: their interiors ride the airport-smoothed DEM raster
    # on purpose.
    #
    # WIDENING THIS WAS TRIED AND MEASURED OUT (2026-08-12, the round's
    # last attempt).  The hypothesis was that HECA's patch faces are
    # flooded by the apt.dat APRON/TAXIWAY seeds and so were being
    # skipped.  A probe of the owner's own point reported its triangle's
    # attribute as **8** — plain INTERP_ALT, already in scope — so the
    # hypothesis is REFUTED.  Passing the whole ``>= INTERP_ALT`` set
    # instead then measured: the interpolated set was UNCHANGED (12,123
    # both ways, owner point 91.13 m and the class identical to the
    # decimal), while 49,717 vertices moved instead of 11,960, 3,771 of
    # them by more than 3 m and one by 32.19 m — the apt.dat surfaces
    # being re-derived from patch rings for no measured gain.  Widening
    # is therefore a deliberate, separately-measured act, not a default.
    pavement_shore = set()
    if _interp_alt_only_tris:
        report = {}
        patch_valued = patch_valued_vertex_indices(tile, vertices)
        # R18-1c: the domain is the PATCH COVERAGE, not the whole
        # attr==8 sub-mesh (see the note above ``patch_coverage_polygon``
        # — at CYXY the road ribbons welded it into a 10.2 km component).
        coverage_result = patch_coverage_polygon(tile)
        n_before = len(_interp_alt_only_tris)
        if coverage_result is None:
            # Inputs unreadable: no interpolation at all.  Never the
            # unscoped domain — that is the leak.
            _interp_alt_only_tris = []
            (coverage, covered) = (None, None)
        else:
            (coverage, covered) = coverage_result
            if covered is None:
                _interp_alt_only_tris = []
            else:
                _interp_alt_only_tris = triangles_inside_coverage(
                    vertices, _interp_alt_only_tris, covered)
        if n_before != len(_interp_alt_only_tris):
            UI.vprint(
                1,
                f"   Patch coverage: {len(_interp_alt_only_tris)} of "
                f"{n_before} INTERP_ALT triangle(s) are inside the patch "
                "rings and take the patch value; the rest are levelled "
                "road ribbons / seawall bands and keep their own (R18-1c).")
    if _interp_alt_only_tris:
        # R18-1b amendment (2026-09-06): a mesher-inserted vertex ON a
        # patch ring segment takes the ring's value there and joins the
        # Dirichlet set — see ``patch_segment_split_values``.  Written
        # BEFORE the solve, column 5 only, for those vertices only.
        try:
            split = patch_segment_split_values(
                tile, vertices, _interp_alt_only_tris, patch_valued)
        except Exception as error:
            split = None
            UI.lvprint(
                1, "WARNING: the patch ring segment-split reading failed; "
                   "inserted vertices on ring segments keep the "
                   "free-interior treatment:", str(error))
        if split:
            for index, value in split.items():
                vertices[6 * index + 5] = value
            patch_valued = set(patch_valued) | set(split)
            UI.vprint(
                1,
                f"   Patch rings: {len(split)} mesher-inserted vertex(es) "
                "lie on a patch ring segment and take the ring's value "
                "there (R18-1b amendment 2026-09-06).")
        # #945: the pavement ring's own shore vertices keep the PAVEMENT
        # value in the final copy below (a seawall node stands 0.5 m off
        # the ring and is never among them).
        pavement_shore = pavement_shore_vertices(tile, vertices,
                                                 water_valued)
        # THE INTERIM BELT (owner RULINGS 2026-09-13cp): a node the
        # vector map wrote a BARE INTERP_ALT edge on — a levelled road
        # ribbon, a seawall band, an OBJ8 patch object — carries an
        # AUTHORED altitude and leaves the free set.  R18-1b's docstring
        # already promises road ribbons come out byte-unchanged; the LEMD
        # canyon is that promise broken inside the coverage.
        if patch_valued is not None:
            ribbon = interp_alt_ribbon_vertex_indices(tile)
            ribbon -= set(patch_valued)
            if ribbon:
                patch_valued = set(patch_valued) | ribbon
                UI.vprint(
                    1,
                    f"   Road ribbons: {len(ribbon)} bare-INTERP_ALT input "
                    "node(s) keep their authored altitude and join the "
                    "Dirichlet set (RULINGS 2026-09-13cp).")
        # THE ENGINE BLENDS THE BANK (owner RULINGS 2026-09-09p (1) /
        # 2026-09-09t): a free vertex inside a BANK ANNULUS takes its
        # altitude LINEAR IN PLAN DISTANCE between the design ring and
        # the bank foot, and joins the Dirichlet set — so the harmonic
        # solve below runs over the remaining free vertices exactly as
        # before, and every other face is bit-identical.
        try:
            blend = bank_annulus_blend_values(
                tile, vertices, _interp_alt_only_tris, patch_valued,
                water_valued)
        except Exception as error:
            blend = None
            UI.lvprint(
                1, "WARNING: the bank annulus blend (RULINGS 2026-09-09t) "
                   "failed; the annulus keeps the graph-harmonic "
                   "treatment:", str(error))
        if blend:
            for index, value in blend.items():
                vertices[6 * index + 5] = value
            patch_valued = set(patch_valued) | set(blend)
            UI.vprint(
                1,
                f"   Bank annulus: {len(blend)} free vertex(es) took the "
                "1:3 bank's own altitude along the ring's normal — "
                f"{BANK_BLEND_STATS.get('ray', 0)} carried by their ring "
                f"station's own daylight ray, "
                f"{BANK_BLEND_STATS.get('fallback', 0)} by the "
                "nearest-boundary fallback where the ray met no foot "
                "(RULINGS 2026-09-09ab); "
                f"{BANK_BLEND_STATS.get('pre_valued_taken', 0)} of them were "
                "already valued by another authority and took the field "
                f"anyway (worst move "
                f"{BANK_BLEND_STATS.get('pre_valued_max_move_m', 0.0):.2f} m),"
                f" {BANK_BLEND_STATS.get('pavement_kept', 0)} pre-valued "
                "vertex(es) stand on PAVEMENT and kept their own profile, "
                f"{BANK_BLEND_STATS.get('boundary_datum_kept', 0)} are the "
                "field's own ring/foot datum (RULINGS 2026-09-09ad).")
        # THE LOUD BAR (RULINGS 2026-09-13cp): a collapsed annulus is not
        # a quiet no-op.  It runs whether or not the blend returned
        # anything — the 1.0.329 defect returned ``{}``.
        audit_bank_annulus(tile, vertices, _interp_alt_only_tris, blend)
        try:
            n_interpolated = interpolate_free_interior_altitudes(
                vertices, _interp_alt_only_tris, patch_valued, report=report)
        except Exception as error:
            # Never break a mesh build over a refinement: the historical
            # per-vertex copy below still runs.
            n_interpolated = 0
            UI.lvprint(
                1, "WARNING: free-interior interpolation (R18-1b) failed, "
                   "interior vertices keep the DEM:", str(error))
        if report:
            UI.vprint(
                1,
                f"   Patch/road interiors: {n_interpolated} free interior "
                f"vertex(es) of {report.get('free', 0)} took their face's "
                "interpolated altitude instead of the DEM"
                + (f"; {report['isolated']} kept their own value in "
                   f"{report.get('isolated_components', 0)} component(s) "
                   "with no authored vertex"
                   if report.get("isolated") else "")
                + ".")
        # R18-1c detector (spec item 3): loud refusal, never a silent
        # clip.  Judged on the vertices the solve MOVED.
        audit_interp_alt_extent(
            tile, vertices, report.get("changed_indices"), coverage, covered)
    lifted_water = set()
    for v1, v2, v3 in interp_alt_tris:
        # WATER IS A DATUM, PER VERTEX (owner RULINGS 2026-09-09z (3)).
        # A vertex shared between this INTERP_ALT triangle and a water or
        # sea triangle was levelled above; copying column 5 over it is
        # exactly the "water lifted to terrain level" the owner read at
        # OTHH, one shore vertex at a time.  The patch sets pavement; it
        # never sets water — and a PAVEMENT RING vertex on the shore is
        # pavement (#945, :func:`pavement_shore_vertices`): the seawall
        # band beside it carries the drop.
        for v in (v1, v2, v3):
            if v in water_valued and v not in pavement_shore:
                if vertices[6 * v + 2] != vertices[6 * v + 5]:
                    lifted_water.add(v)
                continue
            vertices[6 * v + 2] = vertices[6 * v + 5]
        vertices[6 * v1 + 3] = 0
        vertices[6 * v2 + 3] = 0
        vertices[6 * v3 + 3] = 0
        vertices[6 * v1 + 4] = 0
        vertices[6 * v2 + 4] = 0
        vertices[6 * v3 + 4] = 0
    # #2034: a patch-pinned vertex no INTERP_ALT triangle reached (an open
    # ``structure_rim`` foot outside every ring) takes its value too.
    pins = _patch_ring_vertex_indices(tile, vertices, quiet=True)
    if pins is not None:
        stranded = MESH_PINS.pin_stranded_patch_vertices(
            vertices, pins[0], interp_alt_tris, water_valued, pavement_shore)
        if stranded:
            UI.vprint(
                1,
                f"   Patch pins: {len(stranded)} patch-pinned vertex(es) "
                "touched no INTERP_ALT triangle and took their patch value "
                "instead of the DEM (#2034).")
        # ... and so does one the mesher inserted on such a ring (a cut's rim
        # 55 m long between two nodes, #2356), as on every other ring
        split = patch_segment_split_values(
            tile, vertices, MESH_PINS.stranded_inserted(
                TRI_IO.read_node_count(FNAMES.input_node_file(tile)),
                len(vertices) // 6, interp_alt_tris, water_valued),
            pins[0]) if pins[0] else None
        for index, value in (split or {}).items():
            vertices[6 * index + 2] = vertices[6 * index + 5] = value
            vertices[6 * index + 3] = vertices[6 * index + 4] = 0
        if split:
            UI.vprint(
                1,
                f"   Patch rings: {len(split)} mesher-inserted vertex(es) on a ring "
                "no INTERP_ALT triangle touches take the ring's value (#2356).")
    import itertools
    # THE ROAD'S SIDE BANKS (owner RULINGS 2026-11-18d, ``O4_Road_Bank``):
    # the free ground beside a levelled ribbon is cut / filled to it -- a
    # 1:2 bank, or a 2:1 retaining face where no bank fits the width cap.
    try:
        banked = ROAD_BANK.road_bank_values(
            tile, vertices, itertools.chain(
                (v for tri in interp_alt_tris for v in tri), water_valued,
                pins[0] if pins is not None else ()))
    except Exception as error:
        banked = {}
        UI.lvprint(1, "WARNING: the road side banks (RULINGS 2026-11-18d) "
                      "failed; the ground beside the roads keeps the DEM:",
                   str(error))
    for index, value in banked.items():
        vertices[6 * index + 2] = value
        vertices[6 * index + 3] = 0
        vertices[6 * index + 4] = 0
    if banked:
        UI.vprint(
            1,
            f"   Road banks: {len(banked)} free vertex(es) beside the "
            "levelled roads cut or filled to the road's side bank (RULINGS "
            "2026-11-18d).")
    # #2053 round 3: THE HOLD -- the free vertices under an object the mesh
    # holds the cut ground under (auto_patch.terrain_cut_stage.hold)
    # (``fixed`` is lazy: read only when the tile holds an object)
    import auto_patch.terrain_cut_stage as TERRAIN_CUT
    TERRAIN_CUT.hold(tile, vertices, corners, itertools.chain(
        (v for tri in interp_alt_tris for v in tri), water_valued,
        pins[0] if pins is not None else ()), water_valued)
    if lifted_water:
        UI.vprint(
            1,
            f"   Water is a datum: {len(lifted_water)} shore vertex(es) shared "
            "with a patch/road INTERP_ALT triangle kept their levelled "
            "water altitude instead of the patch value (RULINGS "
            "2026-09-09z (3)).")
    if pavement_shore:
        UI.vprint(
            1,
            f"   Shore pavement: {len(pavement_shore)} pavement ring "
            "vertex(es) on the water line kept the patch value; the seawall "
            "band carries the drop to the water (#945).")
    UI.vprint(1, "-> Writing output nodes file.")
    if nodes.header_line is None:  # read from a binary .1.node
        TRI_BIN.write_node_binary(FNAMES.output_node_file(tile),
                                  vertices.reshape(nbr_pt, 6))
    else:
        TRI_IO.write_node_text(FNAMES.output_node_file(tile),
                               nodes.header_line, vertices.reshape(nbr_pt, 6),
                               nodes.trailer_line)
    return vertices


################################################################################
def write_mesh_file(tile, vertices):
    mesh_file_name = FNAMES.mesh_file(tile.build_dir, tile.lat, tile.lon)
    UI.vprint(
        1,
        "-> Writing final mesh to the file " + mesh_file_name,
    )
    # The .ele attribute column is REAL and a degenerate triangle can hold a
    # float in it (post_process_nodes_altitudes reports those once, loudly);
    # the mesh file's own column is read as an int everywhere downstream --
    # read_mesh_file, the mask builders, auto_patch's mesh_sampler -- so the
    # writer normalises it rather than copying it over verbatim.  Neighbor
    # tile builds (step 2.5 masks) read this file concurrently during
    # parallel builds: the writer renames a temporary file into place.
    MESH_IO.write_mesh(mesh_file_name, vertices, FNAMES.output_ele_file(tile),
                       tile.lon, tile.lat,
                       VECT.Vector_Map.dico_attributes["DUMMY"])
    return


################################################################################
def _auto_patch_post_mesh_rebake(tile):
    # auto_patch Phase 2: re-anchor DSF scenery objects against the mesh
    # just written (docs/dsf_object_integration_spec.md, amendment A4 —
    # the hook lives at the END of build_mesh / sort_mesh, not in their
    # callers, so the GUI's per-step Mesh button and Shift-click sort are
    # covered too).  The stage is a step of its own (O4_Object_Stage,
    # #1699): a tile bundle's import runs it alone over the mesh it laid
    # down.  Must NEVER fail the tile.  Beside the masks and imagery steps
    # where the build goes on to them (#1264, O4_Object_Stage_Beside).
    OBJECT_STAGE_BESIDE.run(tile)


################################################################################
def _terminate_mesh_process(process):
    """Stop a still-running external mesh child after a Stop request.

    Ask it to exit politely (``terminate()``), give it up to ~2 s, then
    force-kill.  Idempotent: a no-op for a process that has already
    exited, and never raises.
    """
    if process.poll() is not None:
        return
    try:
        process.terminate()
    except Exception:
        pass
    try:
        process.wait(timeout=2)
    except Exception:
        try:
            process.kill()
        except Exception:
            pass
        try:
            process.wait(timeout=2)
        except Exception:
            pass


################################################################################
def _run_triangulation_process(mesh_cmd):
    """Launch ``mesh_cmd`` and stream its stdout, echoing each line.

    The ``O4_UI_Utils.red_flag`` cancellation flag is polled once per
    output line; when a Stop is requested mid-run the child is stopped
    (see :func:`_terminate_mesh_process`) and the now-dead process is
    returned immediately, without waiting for triangulation to finish.
    Callers detect the cancellation through ``UI.red_flag`` and report it
    via the standard interrupted path (``exit_message_and_bottom_line``).

    Returns the finished ``subprocess.Popen`` so callers can read
    ``returncode`` for the existing retry logic.  With no Stop request the
    behaviour is identical to the previous inline ``Popen`` + readline
    loop.
    """
    import select

    process = subprocess.Popen(
        mesh_cmd,
        stdout=subprocess.PIPE,
        bufsize=0,
        **UI.external_tool_keyword_arguments(),
    )
    while True:
        if UI.red_flag:
            _terminate_mesh_process(process)
            break
        # Triangle4XP goes quiet for minutes between phase lines; a bare
        # readline would sit blocked through a Stop click, so wait on
        # the pipe with a short timeout and re-poll the flag on silence.
        try:
            readable = select.select([process.stdout], [], [], 0.5)[0]
        except Exception:
            readable = [process.stdout]
        if not readable:
            continue
        line = process.stdout.readline()
        if not line:
            break
        try:
            print(CONSOLE.native_tool_text(line)[:-1])
        except Exception:
            pass
    return process


def _refuse_on_broken_proj() -> bool:
    """Report and abort the step when the PROJ runtime failed its self-check.

    A broken PROJ runtime silently degrades a tile (every elevation inset
    fetch fails and the build continues on base DEM only), so the step
    refuses instead — docs/specs/proj-runtime-robustness-spec.md.
    """
    reason = PROJRT.refuse_reason()
    if not reason:
        return False
    UI.lvprint(
        0,
        "ERROR: PROJ runtime is broken — builds are disabled to avoid a "
        "silently degraded tile.",
    )
    UI.lvprint(0, reason)
    UI.exit_message_and_bottom_line("", code="app_component_broken")
    return True


def triangle_switches(min_angle, do_refine, tri_verbosity, output_poly,
                      binary_switch, limit_tris):
    """Triangle4XP's switch string for one run of ``build_mesh``.

    ONE builder for the first run and the lower-angle retries (#874: the
    retry rebuilt the string by hand and dropped ``a``), so a retry differs
    from the first run in the ``q`` angle only.

    ``a`` (no number) = REGIONAL area constraints: the maximum triangle
    area each region record's fifth field carries (the BANK ANNULUS, and
    nothing else — RULINGS 2026-09-09x).  It is read out of the ``.poly``
    only when NOT refining; with ``-r`` Triangle4XP would instead demand
    an ``.area`` file and exit 1 (Triangle4XP.c:11743), so the flag rides
    with ``A`` exactly.
    """
    regional_areas = "a" if do_refine == "A" else ""
    return ("-pq" + "{:.9g}".format(min_angle) + do_refine + regional_areas
            + "uYB" + tri_verbosity + output_poly + binary_switch + limit_tris)


################################################################################
def triangle4xp_command(binary, tri_option, lat, dem, curvature_tol,
                        alt_file, weight_file, poly_file):
    """Triangle4XP's argument vector for one ``build_mesh`` run.

    ``dem`` carries ``nxdem``/``nydem`` and the raster extent
    ``x0``/``y0``/``x1``/``y1`` plus ``nodata``.  ONE builder for
    ``build_mesh`` and the frozen mesh/DSF fixture recipe (#856,
    ``tools/fixtures/make_mesh_dsf_fixture.py``), so the oracle runs the
    mesher exactly as a build does.
    """
    return [
        binary,
        tri_option.strip(),
        "{:.9g}".format(GEO.lon_to_m(lat)),
        "{:.9g}".format(GEO.lat_to_m),
        # "{:d}", never "{:n}": the locale-aware "n" format inserts
        # grouping separators under a non-C LC_NUMERIC (e.g. in-process
        # Qt GUI builds, where QApplication calls setlocale(LC_ALL, ""))
        # and Triangle4XP's atoi("7,345") reads 7 — the mesh then samples
        # a 7x7 phantom DEM and the whole tile flattens.
        "{:d}".format(dem.nxdem),
        "{:d}".format(dem.nydem),
        "{:.9g}".format(dem.x0),
        "{:.9g}".format(dem.y0),
        "{:.9g}".format(dem.x1),
        "{:.9g}".format(dem.y1),
        "{:.9g}".format(dem.nodata),
        "{:.9g}".format(curvature_tol),
        alt_file,
        weight_file,
        poly_file,
    ]


def build_mesh(tile):
    if UI.is_working:
        return 0
    UI.is_working = 1
    UI.red_flag = False
    if _refuse_on_broken_proj():
        return 0
    VECT.scalx = cos((tile.lat + 0.5) * pi / 180)
    UI.logprint(
        "Step 2 for tile lat=", tile.lat, ", lon=", tile.lon, ": starting."
    )
    UI.vprint(
        0,
        "\nStep 2 : Building mesh for tile "
        + FNAMES.short_latlon(tile.lat, tile.lon)
        + " : \n--------\n",
    )
    UI.progress_bar(1, 0)
    REBUILD.claim(tile)             # rebuild data: RULINGS 2026-11-10d
    poly_file = FNAMES.input_poly_file(tile)
    node_file = FNAMES.input_node_file(tile)
    alt_file = FNAMES.alt_file(tile)
    weight_file = FNAMES.weight_file(tile)
    if not os.path.isfile(node_file):
        UI.exit_message_and_bottom_line("\nERROR: Could not find ", node_file,
                                        code="earlier_step_missing")
        return 0
    if not tile.iterate and not os.path.isfile(poly_file):
        UI.exit_message_and_bottom_line("\nERROR: Could not find ", poly_file,
                                        code="earlier_step_missing")
        return 0
    if tile.iterate:
        # ``-r`` reads the previous run's .node / .ele as text; a binary
        # run (O4_TRIANGLE_IO=binary) left them binary (mesh-io-spec §4).
        TRI_BIN.refine_inputs_as_text(node_file,
                                      os.path.splitext(node_file)[0] + ".ele")
    if not tile.iterate:
        if not os.path.isfile(alt_file):
            UI.exit_message_and_bottom_line(
                "\nERROR: Could not find",
                alt_file,
                ". You must run Step 1 first.",
                code="earlier_step_missing",
            )
            return 0
        try:
            fill_nodata = tile.fill_nodata or "to zero"
            # Re-derive the same airport-inset composite as step 1 from the
            # cache directory (disk-state-driven, idempotent) so both steps
            # agree on the elevation source. The first token stays the base,
            # so the raster dimension check below is unchanged; the baked
            # insets already live in the .alt file written in step 1.
            composite_dem = INSETS.assemble_inset_composite_source(
                tile, DEM.drop_missing_pinned_files(tile.custom_dem)
            )
            source = (
                (";" in composite_dem) and composite_dem.split(";")[0]
            ) or composite_dem
            tile.dem = DEM.DEM(
                tile.lat,
                tile.lon,
                source,
                fill_nodata,
                info_only=True,
                elevation_level=getattr(tile, "elevation_level", "auto"),
            )
            # Re-derive the same Phase C1 densification as step 1 (disk
            # state-driven), so nxdem/nydem match the .alt written densely
            # in step 1 and are handed to Triangle4XP at the finer posting.
            INSETS.densify_tile_dem_for_insets(tile)
            if (
                not os.path.getsize(alt_file)
                == 4 * tile.dem.nxdem * tile.dem.nydem
            ):
                UI.exit_message_and_bottom_line(
                    "\nERROR: Cached raster elevation does not match the ",
                    "current custom DEM specs.\n       You must run Step 1 ",
                    "and Step 2 with the same elevation base.",
                    code="elevation_source_unset",
                )
                return 0
        except Exception as e:
            print(e)
            UI.exit_message_and_bottom_line(
                "\nERROR: Could not determine the appropriate source. Please ",
                "check your custom_dem entry.",
                code="elevation_source_unset",
            )
            return 0
    else:
        try:
            usable_dem = DEM.drop_missing_pinned_files(tile.custom_dem)
            source = (
                (";" in usable_dem)
                and usable_dem.split(";")[tile.iterate]
            ) or usable_dem
            tile.dem = DEM.DEM(
                tile.lat,
                tile.lon,
                source,
                fill_nodata=False,
                info_only=True,
                elevation_level=getattr(tile, "elevation_level", "auto"),
            )
            # Match step 1's densified posting for the raster-size check.
            INSETS.densify_tile_dem_for_insets(tile)
            if (
                not os.path.isfile(alt_file)
                or not os.path.getsize(alt_file)
                == 4 * tile.dem.nxdem * tile.dem.nydem
            ):
                tile.dem = DEM.DEM(
                    tile.lat,
                    tile.lon,
                    source,
                    fill_nodata=False,
                    info_only=False,
                    elevation_level=getattr(
                        tile, "elevation_level", "auto"
                    ),
                )
                # Iterative refinement rewrites the raster from the
                # tile.iterate-th user sub-DEM; densify to the Phase C1
                # working grid and re-bake the cached airport insets so the
                # refined raster keeps the meter-class airport terrain at
                # the finer posting (no-op when the feature is gated off --
                # and the bake guards base nodata cells, which this
                # fill_nodata=False load can contain).
                INSETS.densify_tile_dem_for_insets(tile)
                # Mirror the step-1 bake order: tile-wide elevation-level
                # overlay first (base terrain), airport insets last.
                ELEVATION_LEVEL.bake_tile_overlay_into_alt_dem(tile)
                ELEVATION_LEVEL.bake_approach_rings_into_alt_dem(
                    tile, getattr(tile, "dico_airports", None) or {})
                LIDAR_SHORE.fill_rock_holes(tile)
                INSETS.bake_airport_insets_into_alt_dem(tile)
                # owner RULINGS 2026-11-13k: and the terrain models' cut
                # (#2077: and fill, never inside the patch coverage)
                import auto_patch.terrain_cut_stage as TERRAIN_CUT
                _cover = patch_coverage_polygon(tile)
                TERRAIN_CUT.bake(tile, patch_area=None if _cover is None else _cover[0])
                TERRAIN_CUT.write_alt(tile)
        except Exception as e:
            print(e)
            UI.exit_message_and_bottom_line(
                "\nERROR: Could not determine the appropriate source. Please ",
                "check your custom_dem entry.",
                code="elevation_source_unset",
            )
            return 0
    try:
        f = open(node_file, "r")
        input_nodes = int(f.readline().split()[0])
        f.close()
    except:
        UI.exit_message_and_bottom_line("\nERROR: In reading ", node_file,
                                        code="earlier_step_missing")
        return 0

    timer = time.time()
    tri_verbosity = "Q" if UI.verbosity <= 1 else "V"
    output_poly = "P" if UI.cleaning_level else ""
    do_refine = "r" if tile.iterate else "A"
    (max_vertices, floor) = ROCK_MESH.vertex_budget(tile.limit_tris)
    # #2358: what the rocks add comes out of nobody's share, the airports'
    # insets above all (O4_Rock_Mesh.SHARE bounds it)
    added = ROCK_MESH.read(FNAMES.rock_heights_file(tile))["added"]
    max_steiner = max(max_vertices - (input_nodes - added), floor)

    limit_tris = "S" + str(max_steiner)
    # ``b`` = BINARY exchange files (mesh-io-spec §4, RULINGS 2026-10-17a
    # Q6): the default (O4_TRIANGLE_IO=text opts out), only with a Triangle4XP
    # that carries the switch, and never with ``-r`` (it reads a text
    # ``.ele``; Triangle4XP refuses ``-b`` with it) — text otherwise.
    binary_io = TRI_BIN.use_binary_io(Triangle4XP_cmd.strip(),
                                      refine=do_refine == "r")
    binary_switch = "b" if binary_io else ""

    def switches_for(min_angle):
        # The first run and every lower-angle retry: same switches, only
        # the angle differs (#874).
        return triangle_switches(min_angle, do_refine, tri_verbosity,
                                 output_poly, binary_switch, limit_tris)

    Tri_option = switches_for(tile.min_angle)

    weight_array = numpy.ones((1001, 1001), dtype=numpy.float32)
    build_curv_tol_weight_map(tile, weight_array)
    DATA_POSTING.apply_data_posting_weights(tile, weight_array)
    weight_array.tofile(weight_file)
    del weight_array

    # Hack
    # Better meshes by not modifying curv_tol but having limit_tris set
    # tu a reasonable value.
    # curv_tol_scaling = sqrt(tile.dem.nxdem / (3601 * (tile.dem.x1 - tile.dem.x0))
    # )

    mesh_cmd = triangle4xp_command(Triangle4XP_cmd.strip(), Tri_option,
                                   tile.lat, tile.dem, tile.curvature_tol,
                                   alt_file, weight_file, poly_file)

    # §39 (3) THE MESH PRE-FLIGHT (owner RULINGS 2026-09-13an / 13bk):
    # audit the assembled ``.poly`` BEFORE Triangle4XP, so an unmeshable
    # input fails in seconds instead of after a 40-minute Triangle run and
    # a 2.3 M-triangle DSF X-Plane will not load.
    # The binary inputs FIRST: the report beside is pure Python and takes
    # turns with this conversion on the interpreter lock (measured +40-004:
    # 0.2 s alone, 4.4 s beside it), so it starts with Triangle4XP, whose
    # run leaves the lock free (#1264).
    if binary_io:
        mesh_cmd[-1] = TRI_BIN.binary_inputs(node_file, poly_file)
    preflight = _hairline_preflight_beside(poly_file, tile)
    if preflight is None and not hairline_preflight(poly_file, tile):
        return 0

    del tile.dem  # for machines with not much RAM, we do not need it anymore
    tile.dem = None
    UI.vprint(1, "-> Start of the mesh algorithm Triangle4XP.")
    UI.vprint(2, "   Mesh command:", " ".join(mesh_cmd))
    fingers_crossed = _run_triangulation_process(mesh_cmd)
    if preflight is not None:
        preflight.result()                  # a report: it never refuses
    # A Stop click during triangulation terminates the child with a
    # non-zero returncode; report cancellation here so it does not look
    # like a quality failure and (re)start the lower-angle retry loop.
    if UI.red_flag:
        UI.exit_message_and_bottom_line()
        return 0
    time.sleep(0.3)
    fingers_crossed.poll()
    if fingers_crossed.returncode:
        min_angles = [8, 6, 4, 2, 0]
        for min_angle in min_angles:
            if tile.min_angle <= min_angle:
                continue
            UI.vprint(
                0,
                "\nWARNING: Triangle4XP could not achieve the requested quality ",
                "(min_angle) most likely due to an uncatched OSM error.\n",
                f"Reattempting with a lower angle constraint (min_angle={min_angle}).",
            )
            mesh_cmd[1] = switches_for(min_angle)
            fingers_crossed = _run_triangulation_process(mesh_cmd)
            # Do not launch a further retry attempt once cancelled.
            if UI.red_flag:
                UI.exit_message_and_bottom_line()
                return 0
            time.sleep(0.3)
            fingers_crossed.poll()
            if fingers_crossed.returncode == 0:
                break
        else:
            UI.exit_message_and_bottom_line(
                "\nERROR: Triangle4XP really couldn't make it !\n\n",
                "If the reason is not due to the limited amount of ",
                "RAM please\n",
                "file a bug including the .node and .poly files that you\n",
                "will find in ",
                str(tile.build_dir),
                ".\n",
                code="mesh_failed",
            )
            return 0

    if UI.red_flag:
        UI.exit_message_and_bottom_line()
        return 0

    if binary_io:
        TRI_BIN.adopt_binary_outputs(mesh_cmd[-1], FNAMES.output_node_file(tile),
                                     FNAMES.output_ele_file(tile))
    vertices = post_process_nodes_altitudes(tile)

    if UI.red_flag:
        UI.exit_message_and_bottom_line()
        return 0

    write_mesh_file(tile, vertices)
    #
    if UI.cleaning_level:
        try:
            os.remove(FNAMES.weight_file(tile))
        except:
            pass
        try:
            os.remove(FNAMES.output_node_file(tile))
        except:
            pass
        try:
            os.remove(FNAMES.output_ele_file(tile))
        except:
            pass
    if UI.cleaning_level > 2:
        try:
            os.remove(FNAMES.alt_file(tile))
        except:
            pass
        try:
            os.remove(FNAMES.input_node_file(tile))
        except:
            pass
        try:
            os.remove(FNAMES.input_poly_file(tile))
        except:
            pass

    _auto_patch_post_mesh_rebake(tile)

    UI.timings_and_bottom_line(timer)
    UI.logprint(
        "Step 2 for tile lat=", tile.lat, ", lon=", tile.lon, ": normal exit."
    )
    return 1


################################################################################
def sort_mesh(tile):
    if UI.is_working:
        return 0
    UI.is_working = 1
    UI.red_flag = False
    if _refuse_on_broken_proj():
        return 0
    mesh_file = FNAMES.mesh_file(tile.build_dir, tile.lat, tile.lon)
    if not os.path.isfile(mesh_file):
        UI.exit_message_and_bottom_line("\nERROR: Could not find ", mesh_file,
                                        code="earlier_step_missing")
        return 0
    if not os.path.isfile(sort_mesh_cmd.strip()):
        UI.exit_message_and_bottom_line(
            "\nERROR: moulinette is not bundled in this build (upstream binary"
            " has no license terms); mesh re-sort skipped.",
            code="app_component_broken",
        )
        return 0
    sort_mesh_cmd_list = [
        sort_mesh_cmd.strip(),
        str(tile.default_zl),
        mesh_file,
    ]
    UI.vprint(1, "-> Reorganizing mesh triangles.")
    timer = time.time()
    moulinette = _run_triangulation_process(sort_mesh_cmd_list)
    if UI.red_flag:
        UI.exit_message_and_bottom_line()
        return 0
    _auto_patch_post_mesh_rebake(tile)
    UI.timings_and_bottom_line(timer)
    UI.logprint(
        "Moulinette applied for tile lat=",
        tile.lat,
        ", lon=",
        tile.lon,
        " and ZL",
        tile.default_zl,
    )
    return 1


################################################################################
def read_mesh_file(mesh_file):
    """``(mesh_version, nbr_nodes, node_coords, nbr_tris, tri_idx,
    tri_types)`` of a ``.mesh`` (``O4_Mesh_IO.read_mesh``'s arrays, flat):
    ``node_coords`` five per node (lon, lat, altitude in metres, normal x,
    normal y), ``tri_idx`` three 0-based corners per triangle."""
    return MESH_IO.read_mesh(mesh_file).as_legacy_tuple()
##############################################################################
