"""THE PARTITION (RULINGS 2026-09-06g; v1 ``object_anchor.discover_object_pools``
/ ``partition_structures`` and ``obj8_partition.contact_graph`` as v2 code —
v2 never imports v1).

The pack's placed objects are pooled by placed-footprint overlap
(``[rebake] pool_overlap_m``), every genuine solid component of every
member is a welded PART placed in the airport frame with its rendered
elevation (``DEM(anchor) + agl + y``), and two parts within
``contact_epsilon_m`` of each other — surface to surface, in 3-D — are in
CONTACT.  The connected components of the contact graph are the
STRUCTURES; the seat cuts them into clusters after the mesh
(``emit/clusters.py``).

Pass 1, vertex to vertex: ONE k-d tree over every part's points answers
every vertex pair within ε across the pack (welded and coincident
geometry — the bulk of real contacts) and unions their parts.  Pass 2,
the broad phase: a uniform grid on the plan (``contact_grid_cell_m``)
over 3-D boxes expanded by ε (sound: a box gap never exceeds a surface
gap); a pair still in different components is tested vertex-to-triangle
in both directions under ``contact_narrow_budget`` point × triangle
operations; a pair the budget cannot prove apart KEEPS its contact (v1
invariant I-20: over-merging costs centimetres, tearing is
unrecoverable).  Pairs already joined transitively are skipped, so the
edges are a connectivity-equivalent SPANNING subset — the set v1's cut
law was calibrated on (``object_clusters`` module doc).  Measured HECA
(415 members, 55,569 parts): 28.7 s with the pairwise quick-accept,
the global pass below cuts the triangle tests to the unwelded remainder.

Pass 3, THE AUTHORED-FRAME ABUTMENT (owner RULINGS 2026-09-10ay; spec
§17): inside ONE anchor plane (a unit — every placement of it carries
the same ``anchor_z + agl``, so the authored relation between them is
exact) two parts whose plan boxes come within the identity spacing on
both axes, meet over ``abutment_extent_min_m`` of one of them, and whose
authored z intervals lie within ``[rebake] plate_gap_max_m`` ABUT even
though they carry no ε-contact edge — LEMD's T4 departures viaduct, authored 2.24 m
under the terminal kerb it runs along.  An abutment binds NO body; it
GROUPS the two bodies, which then take the senior body's delta.

Pure geometry over numpy; no I/O, no environment.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import typing as _t

import numpy as np

from ..geom.place_matrix import place
from ..model.frame import XY
from . import obj8 as _obj8
from . import pool as _pool

__all__ = ["PlacedPart", "Partition", "partition", "BaseIndex", "Extension",
           "base_index", "extend", "PartAttrs", "part_attrs", "member_attrs",
           "narrow_outcomes", "narrow_ahead", "narrow_block", "component_feet"]


@_dc.dataclass(frozen=True)
class PlacedPart:
    """One welded part in the airport frame: ``pts`` ``(n, 3)`` as
    ``(east, rendered y, north)``, ``tris`` ``(m, 3)`` into ``pts``."""

    pid: int
    member: int
    comp: int
    pts: np.ndarray
    tris: np.ndarray
    base_y: float
    area_m2: float
    centroid: XY
    box_min: np.ndarray
    box_max: np.ndarray
    #: per-triangle boxes ``(m, 3)`` (the narrow phase's prefilter)
    tri_lo: np.ndarray = _dc.field(default=None, repr=False, compare=False)
    tri_hi: np.ndarray = _dc.field(default=None, repr=False, compare=False)
    #: THE GROUND FEET (RULINGS 2026-09-09s (2)): ``(k, 3)`` rows
    #: ``(frame x, frame y, AUTHORED y)`` — the component's lowest solid
    #: vertices within the foot band of its own minimum, spread over the
    #: plan.  Empty for an ELEVATED part (culled in :func:`partition`).
    feet: np.ndarray = _dc.field(default=None, repr=False, compare=False)
    #: THE LINE OBJECT (owner RULINGS 2026-09-10bb; ``airport/line_object``):
    #: a component of a fence / kerb / jet-blast line / light string.  It
    #: forms no body and founds no foot; its ``feet`` are its DRAPE
    #: STATIONS, widened here to one per ``body_feet_span_m``.
    line: bool = False
    #: §16g (7) (1) THE FOOTPRINT POLYGON (owner RULINGS 2026-09-14c item
    #: 1, attributed 14g): ``(k, 2)`` frame ``(x, z)`` — the CONVEX HULL
    #: of this component's placed vertices in plan.  It is computed HERE,
    #: where the geometry is already placed, so the unit law costs the
    #: plan stage no second OBJ8 parse.  ``None`` for a part whose hull
    #: degenerates (fewer than three distinct points), which reads as its
    #: box.
    #: §16g (7) (1) THE FOOTPRINT OUTLINE (owner RULINGS 2026-09-14c item
    #: 1, amended 14j): ONE RING PER BLOB of the union of this
    #: component's projected triangles, each ``(k, 2)`` frame ``(x, z)``
    #: and each simplified OUTWARD.  Computed HERE, where the geometry is
    #: already placed, so the unit law costs the plan stage no second
    #: OBJ8 parse.  Empty where the outline degenerates — the caller then
    #: reads the part by its box.
    rings: tuple = _dc.field(default=(), repr=False, compare=False)
    #: THE SCATTER PIECE (spec §B.2 (4), issue #29): no ring, one foot,
    #: excluded from the weld / broad / narrow / abutment passes; its only
    #: contact edges are the PIECE edges inside its own member
    scatter: bool = False
    #: §16g (10) (4) THE SOLID HEIGHT (owner RULINGS 2026-09-14ah: "a body
    #: whose tallest component's SOLID height reaches chain_min_height_m"),
    #: read LOCALLY — :func:`solid_height`, the largest vertical extent of
    #: the component over one plan cell.  NaN where not computed, and the
    #: plan writer then falls back to the whole-component y extent.
    solid_h: float = float("nan")

    @property
    def plan_box(self) -> tuple[float, float, float, float]:
        """``(min_x, min_y, max_x, max_y)`` in the frame."""
        return (float(self.box_min[0]), float(self.box_min[2]),
                float(self.box_max[0]), float(self.box_max[2]))


@_dc.dataclass(frozen=True)
class Partition:
    parts: tuple[PlacedPart, ...]
    contacts: tuple[tuple[int, int], ...]
    pools: int
    structures: int
    pairs_tested: int
    pairs_unproved: int
    #: THE CROSS-PLACEMENT ABUTMENTS (owner RULINGS 2026-09-10ay; spec
    #: §17): ``(pid, pid)`` pairs of ONE SHARED ANCHOR PLANE that ABUT in
    #: the AUTHORED frame — plan boxes meeting, authored z within
    #: ``[rebake] plate_gap_max_m`` — but carry no ε-contact edge.  They
    #: bind no body; they GROUP the bodies they belong to (``emit/
    #: clusters.py``), which then take the senior body's delta.
    abutments: tuple[tuple[int, int], ...] = ()


def _place(geom: _obj8.ObjGeometry, o: _obj8.PlacedObject, ids: np.ndarray) -> np.ndarray:
    """The object's vertices ``ids`` in the frame with rendered y — the
    authored y read against the placement's own zero (``o.zero_y``, #1102)."""
    v = geom.vertices[ids]
    out = np.empty((ids.shape[0], 3), dtype=float)
    out[:, 0], out[:, 2] = place(o.xy, o.heading_deg, v[:, 0], v[:, 2])
    out[:, 1] = o.anchor_z + o.agl_m + (v[:, 1] - o.zero_y)
    return out


#: One member for the partition: its placement, geometry and genuine
#: components as ``(index into obj8.solid_components, component)``.
MemberGeometry = tuple[_obj8.PlacedObject, _obj8.ObjGeometry,
                       _t.Sequence[tuple[int, _obj8.Component]]]


def _feet(pts: np.ndarray, min_y: float, base_plane: float, band: float, k_max: int
          ) -> np.ndarray:
    """THE GROUND FEET of one placed part (RULINGS 2026-09-09s (2)): its
    vertices whose AUTHORED y (``rendered − base_plane``) lies within
    ``band`` of the component's own minimum ``min_y``, thinned to
    ``k_max`` by farthest-point over the PLAN so a long component's feet
    span it (a 900 m terminal read at one corner is one sample of a
    slope).  Rows ``(x, y, authored y)``; deterministic (the lowest
    vertex, ties by index, starts the walk)."""
    auth = pts[:, 1] - base_plane
    sel = np.nonzero(auth <= min_y + band)[0]
    if sel.shape[0] == 0:
        sel = np.array([int(np.argmin(auth))])
    if sel.shape[0] <= k_max:
        pick = sel
    else:
        plan = pts[sel][:, [0, 2]]
        start = int(np.argmin(auth[sel]))
        chosen = [start]
        d2 = ((plan - plan[start]) ** 2).sum(1)
        while len(chosen) < k_max:
            nxt = int(np.argmax(d2))
            if d2[nxt] <= 0.0:
                break
            chosen.append(nxt)
            d2 = np.minimum(d2, ((plan - plan[nxt]) ** 2).sum(1))
        pick = sel[np.array(sorted(chosen))]
    out = np.empty((pick.shape[0], 3), dtype=float)
    out[:, 0] = pts[pick, 0]
    out[:, 1] = pts[pick, 2]
    out[:, 2] = auth[pick]
    return out


def component_feet(geom: _obj8.ObjGeometry, c: _obj8.Component, band: float, k_max: int
                   ) -> np.ndarray:
    """:func:`_feet` of one genuine component in its AUTHORED frame (no
    placement, zero 0): rows ``(x, z, authored y)`` -- the partition's own
    band and sampling, read before a placement's zero is known
    (``airport/airside_floor``, spec 2120-F R1)."""
    ids = np.unique(np.asarray(c.tris).reshape(-1))
    return _feet(np.asarray(geom.vertices[ids], dtype=float), float(c.min_y), 0.0, band, k_max)


#: §16g (7) (1): how many vertices a footprint ring may carry into the
#: plan.  A hull past this is decimated by every other vertex until it
#: fits — the ring is a CONTACT shape read at ``footprint_touch_m``, not
#: a rendering, and OTHH carries 137,908 of them.
FOOTPRINT_RING_MAX = 16

#: §16g (7) (1): the OUTWARD simplification tolerance, metres — a tenth
#: of ``footprint_touch_m`` at its shipped 0.5 m, so the growth a ring
#: takes is small against the contact it is read at.
OUTLINE_SIMPLIFY_M = 0.05

#: A component past this many plan triangles takes its convex hull
#: instead: the union is the honest shape but a clutter mesh's is not
#: worth its seconds, and the hull is outward.
OUTLINE_TRIS_MAX = 4000

#: §16g (7) (1) THE OUTWARD GROWTH IS BOUNDED (lane ``hecabodies``, issues
#: #6 / #7).  :func:`_outward` doubled its tolerance until the ring fit
#: :data:`FOOTPRINT_RING_MAX`, and for a long THIN component that reached
#: metres: HECA's ``Hangar_Tower/metal_strip_2.obj`` component 117 — a
#: kerb strip whose true plan area is 113 m2 — came out as a 7,385 m2
#: band (a 6.4 m buffer on each side), was chained into ``building13``'s
#: cluster and carried its pad 30 m over the service road the owner says
#: "is not part of building13 and must be free to terrace" (#7).  So the
#: tolerance stops HERE — a small fraction of ``footprint_touch_m`` — and
#: an outline that still needs more than the cap is CUT into pieces that
#: each fit (:func:`_outward_pieces`): more rings, never a fatter one.
#: ``rings_touch`` and ``cluster_outlines`` already read a body as a SET of
#: rings, so nothing downstream changes shape.
OUTWARD_TOL_MAX_M = 0.2

#: A HOLE in a component's outline is FILLED, whatever its size ("holes
#: are dropped", the pre-lane reading, kept).  MEASURED (lane
#: ``hecabodies``): keeping holes over 4 m2 took the room interiors out of
#: HECA's T3 terminal footprint — its cluster pad came out with 436 holes,
#: and the closing build's census rose 61,897 -> 135,782 rows, all of the
#: rise inside the terminal district.  A building's footprint is what its
#: walls enclose; a rail frame around open ground (``metal_strip_2.obj``
#: component 69, 1,235 m2 for 15 m2 of rail) is the price, named.
HOLE_FILL_MAX_M2 = float("inf")

#: WHEN the bounded outline applies (lane ``hecabodies``): only where the
#: pre-lane reading (``_outward``'s doubling, or an all-wall component's
#: convex hull) claims GROSSLY more ground than the outline it contains —
#: more than ``INFLATION_FACTOR`` times its area AND more than
#: ``INFLATION_MIN_M2`` m2 over it.  Everywhere else the pre-lane ring
#: stands byte-for-byte.  MEASURED: bounding EVERY ring re-chained HECA's
#: T3 district (``T23/concrete_3.obj`` 1 ring -> 8, the terminal cluster
#: 2,592 -> 2,653 bodies, its pad from 16 pieces into 4 over 22 m of
#: relief) and the closing census read 6,509 -> 73,562 rows there; the
#: owner's sites need only the gross class (``metal_strip_2`` c117:
#: 7,385 m2 for 113 m2; ``titles_1_yellow`` c0: 1,946 m2 for a line).
INFLATION_FACTOR = 3.0
INFLATION_MIN_M2 = 50.0

#: How deep :func:`_outward_pieces` may bisect before the piece takes its
#: convex hull (2**8 = 256 pieces at most per blob — a bound, not a
#: target: HECA's worst strip needs a few dozen).
OUTWARD_SPLIT_DEPTH = 8


def _outward(poly, tol: float, cap: int):
    """``poly`` simplified to at most ``cap`` vertices and GUARANTEED to
    CONTAIN it (owner RULINGS 2026-09-14j: "never inward — a simplified
    ring must contain the true footprint").

    Buffer OUT by the tolerance, then simplify by it: the simplify error
    is bounded by ``tol`` and the buffer has already paid it, so the
    result covers the original.  The tolerance doubles until the ring
    fits, and the last resort is the convex hull, which contains
    everything by construction."""
    import shapely
    t = tol
    for _ in range(12):
        q = poly.buffer(t, join_style=2).simplify(t)
        if not q.is_valid:
            q = q.buffer(0)
        if (not q.is_empty and q.geom_type == "Polygon" and q.covers(poly)
                and len(q.exterior.coords) <= cap + 1):
            return q
        t *= 2.0
    return shapely.convex_hull(poly)


def _outward_fit(poly, tol: float, tol_max: float, cap: int):
    """:func:`_outward`'s doubling, STOPPED at ``tol_max``: the simplified
    ring that contains ``poly`` and fits ``cap``, or ``None`` when no
    tolerance up to the bound makes it fit."""
    from shapely.geometry import Polygon as _P
    t = tol
    while t <= tol_max + 1e-12:
        q = poly.buffer(t, join_style=2).simplify(t)
        if not q.is_valid:
            q = q.buffer(0)
        if not q.is_empty and q.geom_type == "Polygon" and q.interiors:
            keep = [h for h in q.interiors if _P(h).area > HOLE_FILL_MAX_M2]
            if keep:
                return None        # a real hole: the caller cuts it out
            q = _P(q.exterior)
        if (not q.is_empty and q.geom_type == "Polygon" and q.covers(poly)
                and len(q.exterior.coords) <= cap + 1):
            return q
        t *= 2.0
    return None


def _outward_pieces(poly, tol: float, tol_max: float, cap: int,
                    depth: int = OUTWARD_SPLIT_DEPTH) -> list:
    """§16g (7) (1) bounded: ``poly`` as outward rings that each fit
    ``cap`` with growth at most ``tol_max`` — bisecting the polygon across
    its longer side until every piece fits.  The union of the pieces'
    rings CONTAINS ``poly`` (each piece's ring contains its piece, and the
    pieces tile it), so the owner's 14j "never inward" still holds; the
    last resort at ``depth`` 0 is the piece's convex hull, which contains
    it by construction."""
    import shapely
    from shapely.geometry import box as _box
    q = _outward_fit(poly, tol, tol_max, cap)
    if q is not None:
        return [q]
    if depth <= 0:
        return [shapely.convex_hull(poly)]
    x0, y0, x1, y1 = poly.bounds
    if (x1 - x0) >= (y1 - y0):
        xm = 0.5 * (x0 + x1)
        halves = (_box(x0 - 1.0, y0 - 1.0, xm, y1 + 1.0),
                  _box(xm, y0 - 1.0, x1 + 1.0, y1 + 1.0))
    else:
        ym = 0.5 * (y0 + y1)
        halves = (_box(x0 - 1.0, y0 - 1.0, x1 + 1.0, ym),
                  _box(x0 - 1.0, ym, x1 + 1.0, y1 + 1.0))
    out: list = []
    for h in halves:
        g = poly.intersection(h)
        for part in (g.geoms if hasattr(g, "geoms") else [g]):
            if part.geom_type != "Polygon" or part.is_empty or part.area <= 0.0:
                continue
            out.extend(_outward_pieces(part, tol, tol_max, cap, depth - 1))
    return out or [shapely.convex_hull(poly)]


def plan_hull(pts: "np.ndarray | None",
              tris: "np.ndarray | None" = None) -> "list[np.ndarray]":
    """§16g (7) (1) THE FOOTPRINT POLYGON: the component's TRUE OUTLINE in
    plan — the UNION of its projected triangles — as one ring per
    connected blob, ``(k, 2)`` frame ``(x, z)``.

    ROUND 4 (owner RULINGS 2026-09-14j).  Round 3 used the CONVEX HULL
    and said so; the measurement refuted it against the bar.  The hull
    killed the deck hop (1,489 HECA bodies at 96.20 -> 0) but it BRIDGES
    A CONCAVE NOTCH, so a courtyard terminal's hull still swallowed the
    bodies standing in it: 20 units whose pads span more than a metre
    survived, the worst 581 bodies over 24 pads spanning 29.56 m.  The
    outline is what §16g (7) (1) asked for first.

    Every simplification is OUTWARD (:func:`_outward`): a ring that does
    not contain the true footprint could SPLIT a unit that genuinely
    abuts, and a unit wrongly split is a body seated on ground that is
    not its own.  Growing a ring can only keep a chain that the true
    outline would break, which is the safe direction and is reported.

    A component whose union comes apart into disjoint blobs returns ONE
    RING PER BLOB — ``rings_touch`` reads a body as a SET of rings
    already, so nothing downstream needs to know.  Holes are dropped
    (outward again).  ``[]`` where the outline degenerates, and the
    caller then reads the part by its box, as it always did."""
    if pts is None or len(pts) < 3:
        return []
    if tris is None or len(tris) == 0:
        return _hull_ring(pts)
    import shapely
    xz = np.column_stack((pts[:, 0], pts[:, 2]))
    t_all = xz[tris]                               # (m, 3, 2)
    ar = np.abs((t_all[:, 1, 0] - t_all[:, 0, 0]) * (t_all[:, 2, 1] - t_all[:, 0, 1])
                - (t_all[:, 2, 0] - t_all[:, 0, 0]) * (t_all[:, 1, 1] - t_all[:, 0, 1]))
    t = t_all[ar > 1e-6]
    # A triangle with NO plan area is a WALL seen from above: its footprint
    # is the LINE it stands on.  Until issue #6 a component whose EVERY
    # triangle is vertical took its CONVEX HULL — HECA's
    # ``Hangar_Tower/titles_1_yellow.obj`` lettering band, 0.0 m2 in plan,
    # read 1,946 m2 and nested a second ``building20`` inside the first.
    # Such a component now enters as its wall segments grown by the outline
    # tolerance (outward).  A MIXED component still drops its walls, as it
    # always did: MEASURED (closing HECA build hecabodies_close3) that
    # adding them joined the T3 district's blocks through their facades
    # into ONE 144,831 m2 cluster pad over 22 m of relief (base: pieces of
    # 126,813 / 54,752 m2), 6,509 -> 73,562 census rows in the district.
    flat = t_all[ar <= 1e-6] if len(t) == 0 else t_all[:0]
    # the budget is on the triangles the outline is TAKEN OVER (the pre-lane
    # test counted the plan-area ones; counting all of them sent a facade-
    # heavy component to its hull)
    if len(t) > OUTLINE_TRIS_MAX or len(flat) > OUTLINE_TRIS_MAX:
        return _hull_ring(pts)
    hull_pre = None
    if len(t) == 0:
        hull_pre = _hull_ring(pts)          # the pre-lane reading
    try:
        geoms = []
        if len(t):
            rings = np.concatenate([t, t[:, :1, :]], axis=1)
            geoms.extend(shapely.polygons(rings))
        if len(flat):
            # a collinear triangle's plan footprint is its LONGEST edge
            # (the other two lie on it); one segment per triangle, the
            # duplicates of a wall's two triangles dropped, each grown ON
            # ITS OWN — buffering the UNION of a wall's segments is what
            # GEOS cannot do cheaply (39 s for one 444-triangle light
            # fitting, measured: the noded union falls to snap-rounding)
            e = np.stack([np.hypot(*(flat[:, (k + 1) % 3] - flat[:, k]).T)
                          for k in range(3)], axis=1)
            k = np.argmax(e, axis=1)
            a = flat[np.arange(len(flat)), k]
            b = flat[np.arange(len(flat)), (k + 1) % 3]
            keep = e[np.arange(len(flat)), k] > 1e-6
            seg = np.stack([a[keep], b[keep]], axis=1)
            if len(seg):
                key = np.round(np.sort(seg.reshape(len(seg), 4)
                                       .reshape(len(seg), 2, 2), axis=1), 3)
                _u, first = np.unique(key.reshape(len(seg), 4), axis=0,
                                      return_index=True)
                seg = seg[np.sort(first)]
                with np.errstate(invalid="ignore"):
                    bufs = shapely.buffer(shapely.linestrings(seg),
                                          OUTLINE_SIMPLIFY_M,
                                          cap_style="square",
                                          join_style="mitre")
                geoms.extend(g for g in bufs
                             if g is not None and not g.is_empty)
        if not geoms:
            return _hull_ring(pts)
        u = shapely.union_all(np.asarray(geoms, dtype=object))
        if u.is_empty:
            return _hull_ring(pts)
        if not u.is_valid:
            u = u.buffer(0)
        if hull_pre is not None:
            ha = sum(abs(_ring_area(r)) for r in hull_pre)
            if not _gross(ha, u.area):
                return hull_pre
        out: list = []
        for g in (u.geoms if u.geom_type.startswith("Multi") else [u]):
            if g.is_empty or g.area <= 0.0 or g.geom_type != "Polygon":
                continue
            if hull_pre is None:
                q = _outward(g, OUTLINE_SIMPLIFY_M, FOOTPRINT_RING_MAX)
                if not _gross(q.area, shapely.Polygon(g.exterior).area):
                    r = np.asarray(q.exterior.coords[:-1], dtype=float)
                    if len(r) >= 3:
                        out.append(r)
                    continue
            for q in _outward_pieces(g, OUTLINE_SIMPLIFY_M, OUTWARD_TOL_MAX_M,
                                     FOOTPRINT_RING_MAX):
                r = np.asarray(q.exterior.coords[:-1], dtype=float)
                if len(r) >= 3:
                    out.append(r)
        return out or _hull_ring(pts)
    except Exception:
        return _hull_ring(pts)


#: §16g (10) (4): the plan cell :func:`solid_height` reads a component's
#: vertical extent over.  A wall's top and bottom vertices share their
#: plan position, so any cell reads a wall's full height; a component that
#: FOLLOWS A SLOPE (a fence down a hillside, a ramp) reads its own section
#: plus at most ``grade × cell`` — 0.04 m on a 4 % hill.
SOLID_CELL_M = 1.0

#: §16g (10) (4), issue #69: a triangle at least this steep (its plane's
#: tilt from horizontal, degrees) is a WALL PIECE, and its fall-line chord
#: is wall height.  60° keeps every ramp, roof and floor sheet a sheet
#: (OTHH's terminal road decks are 9 %) and admits a leaning facade.
SOLID_WALL_MIN_TILT_DEG = 60.0


def wall_chord_height(pts: np.ndarray, tris: np.ndarray,
                      min_tilt_deg: float = SOLID_WALL_MIN_TILT_DEG) -> float:
    """THE WALL HEIGHT A TRIANGLE CARRIES (issue #69): over every triangle
    steeper than ``min_tilt_deg``, the vertical extent of its longest
    chord along its own FALL LINE — the in-plane direction of steepest
    rise — measured at one horizontal in-plane station.

    Why: :func:`solid_height`'s cell reading rests on "a wall's top and
    bottom vertices share their plan point", and that premise fails for
    two classes MEASURED on OTHH's terminal (lane ``outlinebisect``):
    a LEANING facade (``OTHH_Terminal_Base_2_3.obj`` comp 257, 17.5 m of
    glass leaning 2.6 m, read 0.29 m) and a near-plumb post whose base and
    head fall either side of a cell line (comp 256, 39.8 m, lean 0.1 m
    across z = 620, read 0.82 m).  Read locally they were LEAVES, the
    terminal's chain broke and its 484,538 m² pad fell into pieces.

    The chord is taken at a station, never across the triangle's run, so
    a fence authored down a hill (vertical panels whose ground line falls
    19 m over 460 m) still reads its 2 m panel — the surfacesettle case —
    and a sheet shallower than the tilt contributes nothing."""
    if pts is None or tris is None or len(pts) == 0 or len(tris) == 0:
        return 0.0
    t = pts[np.asarray(tris)]                        # (n, 3, 3)
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    nn = np.linalg.norm(n, axis=1)
    ok = nn > 1e-12
    if not ok.any():
        return 0.0
    t, n = t[ok], n[ok] / nn[ok, None]
    steep = np.abs(n[:, 1]) <= np.cos(np.radians(min_tilt_deg))
    if not steep.any():
        return 0.0
    t, n = t[steep], n[steep]
    up = np.array([0.0, 1.0, 0.0])
    h = np.cross(up, n)                              # horizontal, in-plane
    h /= np.linalg.norm(h, axis=1)[:, None]
    u = np.cross(n, h)                               # fall line, in-plane
    uy = np.abs(u[:, 1])
    hc = np.einsum("nkj,nj->nk", t, h)               # (n, 3) station
    uc = np.einsum("nkj,nj->nk", t, u)               # (n, 3) along the fall
    o = np.argsort(hc, axis=1)
    hs = np.take_along_axis(hc, o, axis=1)
    us = np.take_along_axis(uc, o, axis=1)
    span = hs[:, 2] - hs[:, 0]
    frac = np.where(span > 1e-9, (hs[:, 1] - hs[:, 0]) / np.where(span > 1e-9, span, 1.0), 0.0)
    u_edge = us[:, 0] + (us[:, 2] - us[:, 0]) * frac
    chord = np.where(span > 1e-9, np.abs(us[:, 1] - u_edge), us.max(1) - us.min(1))
    return float((chord * uy).max())


def solid_height(pts: np.ndarray, cell: float = SOLID_CELL_M,
                 tris: "np.ndarray | None" = None) -> float:
    """THE COMPONENT'S SOLID HEIGHT: the largest ``max(y) − min(y)`` of its
    vertices over any one ``cell`` × ``cell`` plan square (lane
    ``surfacesettle``, issue #22).

    §16g (10) (4) asks whether a body has WALLS, and read it as the
    component's WHOLE y extent — which is the wall height of a building
    but the TERRAIN RELIEF under anything authored to follow the ground.
    MEASURED at TFFJ (pack ``c_FRA - 100_airport - TFFJ_1_Apt``):
    ``north_fence.obj`` component 1943 is a fence 460 m long, 0.37 m of
    plan width, authored down the hill with a 19.17 m y extent; it read
    WALLED, chained with ``gate_north.obj`` into cluster ``unit:30``, and
    its ≤ 16-vertex outward ring (a 10,141 m² hull) was minted as the
    rigid 1 % pad ``building3`` over 16.4 m of DEM relief — 181 of the
    airport's 256 unsettled hard rows and its worst (6.8058 m); the
    ``pad_from_cluster = false`` capture arm leaves 75 / 1.4375 m.
    Local, the fence is a 2 m fence.

    With ``tris`` (the component's triangles, indices into ``pts``) the
    reading is the larger of the cell reading and
    :func:`wall_chord_height` — a leaning facade and a post straddling a
    cell line are walls too (issue #69)."""
    if pts is None or len(pts) == 0:
        return 0.0
    if tris is not None:
        return max(solid_height(pts, cell), wall_chord_height(pts, tris))
    y = pts[:, 1]
    ext = float(y.max() - y.min())
    cx = np.floor(pts[:, 0] / cell).astype(np.int64)
    cz = np.floor(pts[:, 2] / cell).astype(np.int64)
    if cx.min() == cx.max() and cz.min() == cz.max():
        return ext                                  # one cell: the extent
    key = (cx - cx.min()) * (int(cz.max() - cz.min()) + 1) + (cz - cz.min())
    order = np.argsort(key, kind="stable")
    ks, ys = key[order], y[order]
    starts = np.flatnonzero(np.r_[True, ks[1:] != ks[:-1]])
    return float((np.maximum.reduceat(ys, starts)
                  - np.minimum.reduceat(ys, starts)).max())


def _ring_area(r: np.ndarray) -> float:
    """Shoelace area of a ``(k, 2)`` ring."""
    x, y = r[:, 0], r[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def _gross(claimed: float, true: float) -> bool:
    """Does an outline claiming ``claimed`` m2 over ``true`` m2 of footprint
    inflate it GROSSLY (:data:`INFLATION_FACTOR` / :data:`INFLATION_MIN_M2`)?"""
    return (claimed > INFLATION_FACTOR * true
            and claimed - true > INFLATION_MIN_M2)


def _hull_ring(pts: np.ndarray) -> "list[np.ndarray]":
    """The component's plan CONVEX HULL as a single ring — round 3's
    reading, kept as the fallback for a component the outline cannot be
    taken over (a degenerate or enormous one).  It CONTAINS the true
    footprint, so the fallback is outward like everything else."""
    if pts is None or len(pts) < 3:
        return []
    xz = np.unique(np.round(np.column_stack((pts[:, 0], pts[:, 2])), 3),
                   axis=0)
    if len(xz) < 3:
        return []
    order = np.lexsort((xz[:, 1], xz[:, 0]))
    p = xz[order]

    def half(seq) -> list:
        out: list = []
        for q in seq:
            while len(out) >= 2:
                a, b = out[-2], out[-1]
                if ((b[0] - a[0]) * (q[1] - a[1])
                        - (b[1] - a[1]) * (q[0] - a[0])) > 0.0:
                    break
                out.pop()
            out.append(q)
        return out

    ring = np.asarray(half(p)[:-1] + half(p[::-1])[:-1], dtype=float)
    if len(ring) < 3:
        return []
    while len(ring) > FOOTPRINT_RING_MAX:
        ring = ring[::2]
    return [ring]


def placed_parts(members: _t.Sequence[MemberGeometry], foot_band_m: float = 1.0,
                 foot_samples_max: int = 4,
                 line_members: _t.Collection[int] = (),
                 station_span_m: float = 0.0, stations_max: int = 0,
                 scatter_members: _t.Collection[int] = (),
                 contact_only: bool = False,
                 attrs: "_t.Sequence[_t.Sequence[PartAttrs] | None] | None" = None
                 ) -> list[PlacedPart]:
    """Every genuine component of every member as a placed part, in
    member order then component order (deterministic pids).  A member in
    ``line_members`` is a LINE OBJECT (RULINGS 2026-09-10bb): its parts
    are flagged and their feet are widened to the DRAPE STATIONS — one
    per ``station_span_m`` of the part's plan length, capped at
    ``stations_max`` — so the segment seat reads the design surface
    along the whole fence and not at four points of a 5 km run.

    ``contact_only`` (issue #362) places the part for the CONTACT passes
    alone — points, triangles, boxes, area, centroid — and leaves the
    feet, the footprint outline and the solid height unread (no feet, no
    ring, ``solid_h`` NaN).  :func:`extend` re-places a base member's
    components only to test them against an added plate; the outline is a
    shapely union per component and was most of that re-placing.

    ``attrs`` (issue #362) is :func:`member_attrs` per member, derived
    AHEAD by a work pool (``None``, or ``None`` at a member, derives them
    here): the feet, the outline and the solid height are a function of
    the member's own placed components, so who derives them cannot show
    in the parts."""
    parts: list[PlacedPart] = []
    lines = set(line_members)
    scat = set(scatter_members)
    for mi, (o, geom, comps) in enumerate(members):
        is_line = mi in lines
        is_scat = mi in scat and not is_line
        ahead = None if attrs is None or contact_only else attrs[mi]
        for k, (ci, c) in enumerate(comps):
            pts, lt = _part_frame(geom, o, c)
            base_y = float(c.min_y) - o.zero_y   # the member's own zero (#1102)
            a, b, d = pts[lt[:, 0]], pts[lt[:, 1]], pts[lt[:, 2]]
            areas = 0.5 * np.linalg.norm(np.cross(b - a, d - a), axis=1)
            total = float(areas.sum())
            cen = (a + b + d) / 3.0
            if total > 0.0:
                cx = float((cen[:, 0] * areas).sum() / total)
                cy = float((cen[:, 2] * areas).sum() / total)
            else:
                cx, cy = float(pts[:, 0].mean()), float(pts[:, 2].mean())
            if contact_only:
                parts.append(PlacedPart(len(parts), mi, ci, pts, lt, base_y, total,
                                        (cx, cy), pts.min(axis=0), pts.max(axis=0),
                                        np.minimum(np.minimum(a, b), d),
                                        np.maximum(np.maximum(a, b), d),
                                        np.zeros((0, 3), dtype=float), is_line, (),
                                        scatter=is_scat))
                continue
            feet, rings, solid_h = ahead[k] if ahead is not None else part_attrs(
                pts, lt, base_y, o, is_line, is_scat, foot_band_m,
                foot_samples_max, station_span_m, stations_max)
            parts.append(PlacedPart(len(parts), mi, ci, pts, lt, base_y, total,
                                    (cx, cy), pts.min(axis=0), pts.max(axis=0),
                                    np.minimum(np.minimum(a, b), d), np.maximum(np.maximum(a, b), d),
                                    feet, is_line, rings,
                                    scatter=is_scat, solid_h=solid_h))
    return parts


#: ``(feet, rings, solid_h)`` of one placed part — what :func:`part_attrs`
#: derives and a work pool may derive ahead
PartAttrs = tuple[np.ndarray, _t.Any, float]


def _part_frame(geom: _obj8.ObjGeometry, o: _obj8.PlacedObject, c: _obj8.Component
                ) -> tuple[np.ndarray, np.ndarray]:
    """One component PLACED: its own vertices in the frame and its
    triangles re-indexed into them."""
    tris = np.asarray(c.tris)
    ids, inv = np.unique(tris.reshape(-1), return_inverse=True)
    return _place(geom, o, ids), inv.reshape(tris.shape)


def part_attrs(pts: np.ndarray, lt: np.ndarray, min_y: float, o: _obj8.PlacedObject,
               is_line: bool, is_scat: bool, foot_band_m: float,
               foot_samples_max: int, station_span_m: float, stations_max: int
               ) -> PartAttrs:
    """The EXPENSIVE readings of one placed part — its ground feet, its
    footprint outline and its solid height (:func:`placed_parts`' doc)."""
    # §B.2 (4): a scatter piece seats by ONE foot and carries no
    # ring (§16g reads it by its box)
    k_max = 1 if is_scat else foot_samples_max
    if is_line and station_span_m > 0.0 and stations_max > 0:
        span = math.hypot(float(pts[:, 0].max() - pts[:, 0].min()),
                          float(pts[:, 2].max() - pts[:, 2].min()))
        k_max = max(foot_samples_max,
                    min(stations_max, int(math.ceil(span / station_span_m))))
    return (_feet(pts, min_y, o.anchor_z + o.agl_m, foot_band_m, k_max),
            () if is_scat else plan_hull(pts, lt),
            solid_height(pts, tris=lt))


def member_attrs(member: MemberGeometry, is_line: bool, is_scat: bool,
                 foot_band_m: float, foot_samples_max: int,
                 station_span_m: float, stations_max: int) -> list[PartAttrs]:
    """:func:`part_attrs` of every component of ONE member, in component
    order — the unit of work a pool worker derives from its own parse."""
    o, geom, comps = member
    out = []
    for _ci, c in comps:
        pts, lt = _part_frame(geom, o, c)
        out.append(part_attrs(pts, lt, float(c.min_y) - o.zero_y, o, is_line, is_scat,
                              foot_band_m, foot_samples_max, station_span_m,
                              stations_max))
    return out


def _piece_edges(parts: _t.Sequence[PlacedPart], touch_m: float) -> list[tuple[int, int]]:
    """THE PIECE EDGES (spec §B.2 (4)): inside ONE member, two scatter
    parts whose PLAN boxes come within ``touch_m`` (``[placement]
    footprint_touch_m`` — §16g's number) are one PIECE — a palm's trunk
    and fronds, a person's sub-meshes, a cart and its wheels.  Each piece
    is stated as a spanning CHAIN in pid order, so ``bodies_of_plan``
    reads it as one body.  No edge ever crosses members (10bb's sentence
    for the line class: it never forms a rigid body with what it
    touches).  One ``STRtree`` ``dwithin`` query per member."""
    import shapely
    by_member: dict[int, list[PlacedPart]] = {}
    for p in parts:
        if p.scatter:
            by_member.setdefault(p.member, []).append(p)
    edges: list[tuple[int, int]] = []
    for _mi, ps in sorted(by_member.items()):
        if len(ps) < 2:
            continue
        lo = np.array([p.box_min for p in ps])
        hi = np.array([p.box_max for p in ps])
        boxes = shapely.box(lo[:, 0], lo[:, 2], hi[:, 0], hi[:, 2])
        tree = shapely.STRtree(boxes)
        a, b = tree.query(boxes, predicate="dwithin", distance=touch_m)
        keep = a < b
        uf = _UnionFind(len(ps))
        for i, j in zip(a[keep].tolist(), b[keep].tolist()):
            uf.union(i, j)
        groups: dict[int, list[int]] = {}
        for i in range(len(ps)):
            groups.setdefault(uf.find(i), []).append(ps[i].pid)
        for g in groups.values():
            g.sort()
            edges.extend(zip(g[:-1], g[1:]))
    return edges


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.p = list(range(n))

    def find(self, a: int) -> int:
        p = self.p
        while p[a] != a:
            p[a] = p[p[a]]
            a = p[a]
        return a

    def union(self, a: int, b: int) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return False
        self.p[ra] = rb
        return True

    def groups(self) -> int:
        return len({self.find(i) for i in range(len(self.p))})


def _pools(parts: _t.Sequence[PlacedPart], n_members: int, overlap_m: float) -> int:
    """Members whose placed solid boxes overlap within ``overlap_m``
    (transitively) are one pool — v1 ``discover_object_pools``; a count
    for the record (the grid broad phase below already bounds the search)."""
    if n_members == 0:
        return 0
    lo = np.full((n_members, 2), np.inf)
    hi = np.full((n_members, 2), -np.inf)
    for p in parts:
        lo[p.member] = np.minimum(lo[p.member], p.box_min[[0, 2]])
        hi[p.member] = np.maximum(hi[p.member], p.box_max[[0, 2]])
    uf = _UnionFind(n_members)
    order = np.argsort(lo[:, 0])
    active: list[int] = []
    for i in order:
        if not np.isfinite(lo[i, 0]):
            continue
        active = [j for j in active if hi[j, 0] + overlap_m >= lo[i, 0]]
        for j in active:
            if lo[i, 1] <= hi[j, 1] + overlap_m and lo[j, 1] <= hi[i, 1] + overlap_m:
                uf.union(int(i), int(j))
        active.append(int(i))
    return uf.groups()


def _broad_pairs(parts: _t.Sequence[PlacedPart], eps: float) -> np.ndarray:
    """Pass 2's candidates: every ``(pid, pid)`` whose 3-D boxes come within
    ``eps`` on every axis — a sort-sweep on the east axis, the other two
    axes filtered per slice in numpy (v1 used a grid; the sweep has no
    cell parameter to tune and no bucket duplicates)."""
    n = len(parts)
    if n < 2:
        return np.zeros((0, 2), dtype=int)
    lo = np.array([p.box_min for p in parts])
    hi = np.array([p.box_max for p in parts])
    order = np.argsort(lo[:, 0], kind="stable")
    smin = lo[order, 0]
    out: list[np.ndarray] = []
    for i in range(n):
        k = int(order[i])
        j = int(np.searchsorted(smin, hi[k, 0] + eps, side="right"))
        if j <= i + 1:
            continue
        cand = order[i + 1:j]
        m = ((lo[cand, 1] - eps <= hi[k, 1]) & (lo[k, 1] - eps <= hi[cand, 1])
             & (lo[cand, 2] - eps <= hi[k, 2]) & (lo[k, 2] - eps <= hi[cand, 2]))
        if m.any():
            c = cand[m]
            out.append(np.stack([np.full(c.shape[0], k), c], axis=1))
    if not out:
        return np.zeros((0, 2), dtype=int)
    pairs = np.unique(np.sort(np.concatenate(out), axis=1), axis=0)
    # touching / overlapping boxes first: their contacts union early and
    # the box-gap pairs behind them mostly skip as already joined
    gap = np.maximum(lo[pairs[:, 0]] - hi[pairs[:, 1]], lo[pairs[:, 1]] - hi[pairs[:, 0]]).max(axis=1)
    return pairs[np.argsort(gap, kind="stable")]


def _weld_pairs(parts: _t.Sequence[PlacedPart], mm: float) -> np.ndarray:
    """Pass 1: parts sharing a vertex POSITION to ``mm`` (v1 ``weld_parts``
    across the pool — exporters duplicate a position per seam, and
    adjoining objects are authored to meet exactly): ``(pid, pid)`` pairs."""
    if not parts:
        return np.zeros((0, 2), dtype=int)
    pts = np.concatenate([p.pts for p in parts])
    owner = np.concatenate([np.full(p.pts.shape[0], p.pid, dtype=np.int64) for p in parts])
    q = np.round(pts / mm).astype(np.int64)
    q -= q.min(axis=0)
    span = q.max(axis=0) + 1
    key = (q[:, 0] * span[1] + q[:, 1]) * span[2] + q[:, 2]
    order = np.argsort(key, kind="stable")
    key, owner = key[order], owner[order]
    same = key[1:] == key[:-1]
    diff = owner[1:] != owner[:-1]
    m = same & diff
    if not m.any():
        return np.zeros((0, 2), dtype=int)
    pairs = np.stack([owner[:-1][m], owner[1:][m]], axis=1)
    return np.unique(np.sort(pairs, axis=1), axis=0)


def _inside(pts: np.ndarray, lo: np.ndarray, hi: np.ndarray, eps: float) -> np.ndarray:
    """The points of ``pts`` inside the ``eps``-grown box.

    AXIS BY AXIS, IN PLACE (lane ``v2cost2``, RULINGS 2026-09-14q item 2):
    ``((pts >= lo - eps) & (pts <= hi + eps)).all(axis=1)`` builds two
    ``(n, 3)`` boolean temporaries and then reduces them — at OTHH this
    runs 2.78 M times and the ``ufunc.reduce`` behind ``.all`` was 58 s of
    the partition.  Six ``(n,)`` comparisons anded in place give the
    SAME booleans with no reduction and no ``(n, 3)`` temporary."""
    x = pts[:, 0]
    m = x >= lo[0] - eps
    np.logical_and(m, x <= hi[0] + eps, out=m)
    y = pts[:, 1]
    np.logical_and(m, y >= lo[1] - eps, out=m)
    np.logical_and(m, y <= hi[1] + eps, out=m)
    z = pts[:, 2]
    np.logical_and(m, z >= lo[2] - eps, out=m)
    np.logical_and(m, z <= hi[2] + eps, out=m)
    return pts[m]


def _sum3(m: np.ndarray) -> np.ndarray:
    """``m.sum(1)`` of an ``(n, 3)`` float array, BIT FOR BIT, as three
    column adds (issue #362).

    numpy reduces a 3-long row as ``((0.0 + m0) + m1) + m2`` — the leading
    ``0.0`` is its own (it is what turns a row of ``-0.0`` into ``+0.0``),
    so it is kept here.  Reduced along axis 1 that is one short inner loop
    per ROW; as columns it is three vector adds, and the ten sums of
    :func:`_point_tri_dist2_rows` were 70 of the narrow pass's 256
    profiled seconds at OTHH.  Twin: ``test_v2partextend.py``."""
    return ((0.0 + m[:, 0]) + m[:, 1]) + m[:, 2]


def _point_tri_dist2_rows(p: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    """Row-wise squared point-to-triangle distance for ``(n, 3)`` rows."""
    ab, ac, ap = b - a, c - a, p - a
    d1 = _sum3(ab * ap); d2 = _sum3(ac * ap)
    bp = p - b
    d3 = _sum3(ab * bp); d4 = _sum3(ac * bp)
    cp = p - c
    d5 = _sum3(ab * cp); d6 = _sum3(ac * cp)
    vc = d1 * d4 - d3 * d2
    vb = d5 * d2 - d1 * d6
    va = d3 * d6 - d5 * d4
    denom = va + vb + vc
    with np.errstate(divide="ignore", invalid="ignore"):
        v = np.where(denom != 0, vb / denom, 0.0)
        w = np.where(denom != 0, vc / denom, 0.0)
        s_ab = np.clip(np.where(d1 - d3 != 0, d1 / (d1 - d3), 0.0), 0.0, 1.0)
        s_ac = np.clip(np.where(d2 - d6 != 0, d2 / (d2 - d6), 0.0), 0.0, 1.0)
        den_bc = (d4 - d3) + (d5 - d6)
        s_bc = np.clip(np.where(den_bc != 0, (d4 - d3) / den_bc, 0.0), 0.0, 1.0)
    inside = (va >= 0) & (vb >= 0) & (vc >= 0)
    q = a + v[:, None] * ab + w[:, None] * ac
    q = np.where(inside[:, None], q, a + s_ab[:, None] * ab)
    on_ac = (~inside) & (d2 >= 0) & (d6 <= 0)
    q = np.where(on_ac[:, None], a + s_ac[:, None] * ac, q)
    on_bc = (~inside) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0) & (vc <= 0)
    q = np.where(on_bc[:, None], b + s_bc[:, None] * (c - b), q)
    d = _sum3((p - q) ** 2)
    dv = np.minimum(np.minimum(_sum3((p - a) ** 2), _sum3((p - b) ** 2)),
                    _sum3((p - c) ** 2))
    return np.minimum(d, dv)


def _narrow_rows(src: PlacedPart, dst: PlacedPart, eps: float, budget: int
                 ) -> tuple[np.ndarray, np.ndarray] | None | bool:
    """The ``(points, triangle indices)`` rows testing ``src``'s vertices
    inside ``dst``'s box against the ``dst`` triangles whose own boxes
    reach within ``eps`` of each point; ``True`` when the candidate ×
    triangle screen would exceed ``budget`` (unproved), ``None`` when
    nothing is left to test (proved apart in this direction)."""
    cand = _inside(src.pts, dst.box_min, dst.box_max, eps)
    if cand.shape[0] == 0:
        return None
    lo = cand.min(axis=0) - eps
    hi = cand.max(axis=0) + eps
    # the same axis-by-axis screen as :func:`_inside` (14q item 2): no
    # (n, 3) temporary, no ``.all`` reduction, the same booleans
    thi_all, tlo_all = dst.tri_hi, dst.tri_lo
    kmask = thi_all[:, 0] >= lo[0]
    np.logical_and(kmask, tlo_all[:, 0] <= hi[0], out=kmask)
    np.logical_and(kmask, thi_all[:, 1] >= lo[1], out=kmask)
    np.logical_and(kmask, tlo_all[:, 1] <= hi[1], out=kmask)
    np.logical_and(kmask, thi_all[:, 2] >= lo[2], out=kmask)
    np.logical_and(kmask, tlo_all[:, 2] <= hi[2], out=kmask)
    keep = np.nonzero(kmask)[0]
    if keep.shape[0] == 0:
        return None
    if cand.shape[0] * keep.shape[0] > budget:
        return True
    tlo = dst.tri_lo[keep] - eps
    thi = dst.tri_hi[keep] + eps
    # the point x triangle screen, likewise per axis: the (n, k, 3)
    # pair of boolean temporaries and their ``.all(axis=2)`` were the
    # heaviest reduction in the pass
    c0 = cand[:, 0][:, None]
    m = c0 >= tlo[None, :, 0]
    np.logical_and(m, c0 <= thi[None, :, 0], out=m)
    c1 = cand[:, 1][:, None]
    np.logical_and(m, c1 >= tlo[None, :, 1], out=m)
    np.logical_and(m, c1 <= thi[None, :, 1], out=m)
    c2 = cand[:, 2][:, None]
    np.logical_and(m, c2 >= tlo[None, :, 2], out=m)
    np.logical_and(m, c2 <= thi[None, :, 2], out=m)
    pi, ki = np.nonzero(m)
    if pi.shape[0] == 0:
        return None
    return cand[pi], keep[ki]


def _narrow_pass(parts: _t.Sequence[PlacedPart], pairs: _t.Sequence[tuple[int, int]],
                 eps: float, budget: int, chunk_rows: int, uf: _UnionFind
                 ) -> tuple[list[tuple[int, int]], int]:
    """Vertex-to-triangle both ways for the ``pairs`` still apart in
    ``uf``, BATCHED: the rows of many pairs are stacked and reduced in one
    numpy call (the per-pair small-array overhead was the cost: HECA
    152 k pairs); a batch's contacts are unioned before the next, so a
    pair joined transitively by an earlier batch is skipped untested (v1
    ``contact_graph``: the spanning subset).  Returns the contact edges
    found and the number of pairs left unproved."""
    e2 = eps * eps
    edges: list[tuple[int, int]] = []
    unproved = 0
    buf: list[list[np.ndarray]] = [[], [], [], [], []]
    batch: list[tuple[int, int]] = []
    rows = 0

    def flush() -> None:
        nonlocal rows
        if buf[0]:
            d = _point_tri_dist2_rows(*(np.concatenate(x) for x in buf[:4]))
            ids = np.concatenate(buf[4])
            for i in np.unique(ids[d <= e2]).tolist():
                a, b = batch[i]
                if uf.union(a, b) or parts[a].member == parts[b].member:
                    edges.append((a, b))
        for x in buf:
            x.clear()
        batch.clear()
        rows = 0

    for x, y in pairs:
        # RULINGS 2026-09-10i (1): a pair of ONE PLACEMENT is tested and
        # RECORDED even when the two are already joined transitively — the
        # spanning subset (v1's law) left the seat unable to see that two
        # components of one file TOUCH, and the across-placement cut then
        # ran along the path between them (LEMD ZNTWR c0/c4: 16 mm apart,
        # no direct edge, 2.767 m apart after the seat).
        if uf.find(x) == uf.find(y) and parts[x].member != parts[y].member:
            continue
        pa, pb = parts[x], parts[y]
        doubt = False
        idx = len(batch)
        batch.append((x, y))
        for src, dst in ((pa, pb), (pb, pa)):
            r = _narrow_rows(src, dst, eps, budget)
            if r is None:
                continue
            if r is True:
                doubt = True
                continue
            pts, ti = r
            t = dst.tris[ti]
            buf[0].append(pts); buf[1].append(dst.pts[t[:, 0]])
            buf[2].append(dst.pts[t[:, 1]]); buf[3].append(dst.pts[t[:, 2]])
            buf[4].append(np.full(pts.shape[0], idx))
            rows += pts.shape[0]
        if doubt:
            unproved += 1
            if uf.union(x, y) or pa.member == pb.member:   # merge on doubt (I-20)
                edges.append((x, y))
        if rows >= chunk_rows:
            flush()
    flush()
    return edges, unproved


# ── THE NARROW PASS ON A WORK POOL (issue #362) ──────────────────────────
#
# A pair's verdict is a function of the two parts alone: the rows its two
# directions stack, whether any of them comes within ε (TOUCH) and whether
# a direction went over budget (DOUBT).  Only what the pass DOES with a
# verdict is sequential — skip a pair already joined, merge on doubt at
# once, union a batch's touches when ``chunk_rows`` rows have been stacked.
# So the workers read the verdict of EVERY pending pair (the serial pass
# skips the joined ones untested: measured 28 % at OTHH, 31 % at HECA,
# ``docs/perf/measure362-pairs.md``) and :func:`_narrow_replay` walks
# :func:`_narrow_pass`'s own loop over the recorded verdicts — the same
# skips, the same flush points, the same unions in the same order.

TOUCH, DOUBT = 1, 2

#: fewer pending pairs than this are not worth a pool
NARROW_POOL_MIN_PAIRS = 20_000


def narrow_outcomes(parts: _t.Sequence, pairs: _t.Sequence[tuple[int, int]],
                    eps: float, budget: int, chunk_rows: int
                    ) -> tuple[np.ndarray, np.ndarray]:
    """Per pair of ``pairs``: the rows its two directions stack (what
    :func:`_narrow_pass` adds to its batch) and its flags (:data:`TOUCH`,
    :data:`DOUBT`).  Order-free: a row's distance does not depend on the
    rows stacked beside it, so any blocking of ``pairs`` gives these
    arrays.  ``parts`` needs ``pts`` / ``tris`` / ``tri_lo`` / ``tri_hi`` /
    ``box_min`` / ``box_max`` only."""
    e2 = eps * eps
    nrows = np.zeros(len(pairs), dtype=np.int64)
    flags = np.zeros(len(pairs), dtype=np.uint8)
    buf: list[list[np.ndarray]] = [[], [], [], [], []]
    rows = 0

    def flush() -> None:
        nonlocal rows
        if buf[0]:
            d = _point_tri_dist2_rows(*(np.concatenate(x) for x in buf[:4]))
            ids = np.concatenate(buf[4])
            flags[np.unique(ids[d <= e2])] |= TOUCH
        for x in buf:
            x.clear()
        rows = 0

    for k, (x, y) in enumerate(pairs):
        pa, pb = parts[x], parts[y]
        for src, dst in ((pa, pb), (pb, pa)):
            r = _narrow_rows(src, dst, eps, budget)
            if r is None:
                continue
            if r is True:
                flags[k] |= DOUBT
                continue
            pts, ti = r
            t = dst.tris[ti]
            buf[0].append(pts); buf[1].append(dst.pts[t[:, 0]])
            buf[2].append(dst.pts[t[:, 1]]); buf[3].append(dst.pts[t[:, 2]])
            buf[4].append(np.full(pts.shape[0], k))
            nrows[k] += pts.shape[0]
            rows += pts.shape[0]
        if rows >= chunk_rows:
            flush()
    flush()
    return nrows, flags


def _narrow_replay(parts: _t.Sequence[PlacedPart], pairs: _t.Sequence[tuple[int, int]],
                   nrows: np.ndarray, flags: np.ndarray, chunk_rows: int,
                   uf: _UnionFind) -> tuple[list[tuple[int, int]], int]:
    """:func:`_narrow_pass` over RECORDED verdicts (:func:`narrow_outcomes`
    of every pair): its loop line for line, with the geometry replaced by
    the record.  Same edges in the same order, same ``unproved``, same
    union-find."""
    edges: list[tuple[int, int]] = []
    unproved = 0
    batch: list[tuple[int, int]] = []        # the batch's TOUCHING pairs, in order
    rows = 0
    nrows, flags = nrows.tolist(), flags.tolist()

    def flush() -> None:
        nonlocal rows
        for a, b in batch:
            if uf.union(a, b) or parts[a].member == parts[b].member:
                edges.append((a, b))
        batch.clear()
        rows = 0

    for k, (x, y) in enumerate(pairs):
        if uf.find(x) == uf.find(y) and parts[x].member != parts[y].member:
            continue
        if flags[k] & TOUCH:
            batch.append((x, y))
        rows += nrows[k]
        if flags[k] & DOUBT:
            unproved += 1
            if uf.union(x, y) or parts[x].member == parts[y].member:
                edges.append((x, y))
        if rows >= chunk_rows:
            flush()
    flush()
    return edges, unproved


class _PartView:
    """The six arrays the narrow pass reads of one part."""

    __slots__ = ("pts", "tris", "tri_lo", "tri_hi", "box_min", "box_max")


class _SharedParts:
    """``parts[pid]`` over a :class:`pool.SharedArrays` of the placed parts
    (:func:`_share_parts`): views into the shared pages, never a copy."""

    def __init__(self, arrays: _t.Mapping[str, np.ndarray]) -> None:
        self._a = arrays
        self._seen: dict[int, _PartView] = {}

    def __getitem__(self, pid: int) -> _PartView:
        v = self._seen.get(pid)
        if v is None:
            a = self._a
            p0, p1 = a["pts_off"][pid], a["pts_off"][pid + 1]
            t0, t1 = a["tri_off"][pid], a["tri_off"][pid + 1]
            v = _PartView()
            v.pts, v.tris = a["pts"][p0:p1], a["tris"][t0:t1]
            v.tri_lo, v.tri_hi = a["tri_lo"][t0:t1], a["tri_hi"][t0:t1]
            v.box_min, v.box_max = a["box_min"][pid], a["box_max"][pid]
            if len(self._seen) > 4096:
                self._seen.clear()
            self._seen[pid] = v
        return v


def _share_parts(parts: _t.Sequence[PlacedPart], pairs: np.ndarray) -> dict:
    """The arrays of the parts ``pairs`` names, stacked (a part no pair
    names takes no room), and the pairs themselves."""
    used = np.zeros(len(parts), dtype=bool)
    used[pairs.reshape(-1)] = True
    ps = [p for p, u in zip(parts, used.tolist()) if u]
    pn = np.array([p.pts.shape[0] if u else 0 for p, u in zip(parts, used.tolist())],
                  dtype=np.int64)
    tn = np.array([p.tris.shape[0] if u else 0 for p, u in zip(parts, used.tolist())],
                  dtype=np.int64)
    cat = lambda xs, w, dt: (np.concatenate(xs) if xs
                             else np.zeros((0, w), dtype=dt))      # noqa: E731
    return {"pts": cat([p.pts for p in ps], 3, float),
            "tris": cat([np.asarray(p.tris, dtype=np.int64) for p in ps], 3, np.int64),
            "tri_lo": cat([p.tri_lo for p in ps], 3, float),
            "tri_hi": cat([p.tri_hi for p in ps], 3, float),
            "pts_off": np.concatenate(([0], np.cumsum(pn))),
            "tri_off": np.concatenate(([0], np.cumsum(tn))),
            "box_min": np.array([p.box_min for p in parts], dtype=float).reshape(-1, 3),
            "box_max": np.array([p.box_max for p in parts], dtype=float).reshape(-1, 3),
            "pairs": pairs}


def narrow_block(_state, task: tuple) -> tuple[np.ndarray, np.ndarray]:
    """THE POOLED UNIT: :func:`narrow_outcomes` of pairs ``lo:hi`` of the
    shared pair list, read off the shared parts."""
    spec, lo, hi, eps, budget, chunk_rows = task
    arrays = _pool.attach(spec)
    return narrow_outcomes(_SharedParts(arrays), arrays["pairs"][lo:hi].tolist(),
                           eps, budget, chunk_rows)


def narrow_ahead(pool: "_pool.WorkPool | None", parts: _t.Sequence[PlacedPart],
                 pairs: _t.Sequence[tuple[int, int]], eps: float, budget: int,
                 chunk_rows: int) -> tuple[np.ndarray, np.ndarray] | None:
    """:func:`narrow_outcomes` of every pair, from ``pool`` — or ``None``
    (no pool, too few pairs, no shared memory): the serial pass runs."""
    n = len(pairs)
    if pool is None or not pool.parallel or n < NARROW_POOL_MIN_PAIRS:
        return None
    try:
        shared = _pool.SharedArrays(
            _share_parts(parts, np.asarray(pairs, dtype=np.int64).reshape(-1, 2)))
    except OSError:
        return None
    with shared:
        step = max(2_000, -(-n // (pool.workers * 16)))
        tasks = [(shared.spec, lo, min(lo + step, n), eps, budget, chunk_rows)
                 for lo in range(0, n, step)]
        got = pool.try_map(narrow_block, tasks,
                           what="pack partition: narrow contacts", unit="pair blocks")
    if got is None:
        return None
    return (np.concatenate([g[0] for g in got]), np.concatenate([g[1] for g in got]))


def _abutment_pairs(parts: _t.Sequence[PlacedPart], anchor_of_member: _t.Sequence[int],
                    gap_m: float, extent_min_m: float, spacing_m: float,
                    uf: "_UnionFind") -> list[tuple[int, int]]:
    """THE AUTHORED-FRAME ABUTMENT (owner RULINGS 2026-09-10ay; spec §17).

    Two parts ABUT when their plan boxes come within ``spacing_m``
    (``emit.identity.min_distinct_spacing_m`` — two points closer than it
    are the same point to every emit law) on BOTH plan axes, they meet
    along at least ``extent_min_m`` of one of them (so a corner graze is
    not an abutment), and their authored z intervals lie within ``gap_m``
    of each other — a viaduct deck's kerb edge meeting the terminal's
    kerb 2.2 m above it, a pier standing under its own deck, the next
    deck slab end-to-end with this one.

    THE FRAME.  The test is the AUTHORED one, so it is confined to parts
    whose members share ONE ANCHOR PLANE (``anchor_of_member``, the
    plan's unit key): inside a unit every placement carries the same
    ``anchor_z + agl``, so the placed y HERE differs from the authored y
    by one constant and the authored relation is exact.  Across units the
    anchor ground differs by the DEM — that is what separated LEMD's T4
    viaduct from its terminal in the first place — and nothing about the
    authored relation is known, so no pair is proposed.

    A pair already in one contact component is skipped: it is one body
    already, and grouping it would be a no-op.  The pairs bind no body —
    ``emit/clusters.py`` groups the BODIES they fall in."""
    if gap_m <= 0.0 or extent_min_m <= 0.0 or len(parts) < 2:
        return []
    cand = _broad_pairs(parts, gap_m)
    if cand.shape[0] == 0:
        return []
    lo = np.array([p.box_min for p in parts])
    hi = np.array([p.box_max for p in parts])
    anc = np.array([anchor_of_member[p.member] for p in parts])
    line = np.array([p.line for p in parts])
    a, b = cand[:, 0], cand[:, 1]
    # the signed plan OVERLAP on each axis (negative = a gap) and the
    # authored z gap (negative = the intervals overlap)
    ox = np.minimum(hi[a, 0], hi[b, 0]) - np.maximum(lo[a, 0], lo[b, 0])
    oz = np.minimum(hi[a, 2], hi[b, 2]) - np.maximum(lo[a, 2], lo[b, 2])
    gy = np.maximum(lo[a, 1] - hi[b, 1], lo[b, 1] - hi[a, 1])
    m = ((anc[a] == anc[b]) & ~line[a] & ~line[b]
         & (np.minimum(ox, oz) >= -spacing_m)
         & (np.maximum(ox, oz) >= extent_min_m)
         & (gy <= gap_m))
    if not m.any():
        return []
    pid = np.array([p.pid for p in parts])
    return [(int(pid[x]), int(pid[y])) for x, y in cand[m].tolist()
            if uf.find(int(pid[x])) != uf.find(int(pid[y]))]


def partition(members: _t.Sequence[MemberGeometry], eps: float, weld_mm: float, budget: int,
              pool_overlap_m: float, chunk_rows: int, foot_band_m: float = 1.0,
              foot_samples_max: int = 4, elevated_base_m: float | None = None,
              line_members: _t.Collection[int] = (),
              station_span_m: float = 0.0, stations_max: int = 0,
              anchor_of_member: _t.Sequence[int] = (),
              abutment_gap_m: float = 0.0,
              abutment_extent_min_m: float = 0.0,
              abutment_spacing_m: float = 0.0,
              scatter_members: _t.Collection[int] = (),
              piece_touch_m: float = 0.0,
              attrs: "_t.Sequence[_t.Sequence[PartAttrs] | None] | None" = None,
              pool: "_pool.WorkPool | None" = None) -> Partition:
    """Parts, the spanning contact edges, and the pool / structure counts
    (module doc).  With ``elevated_base_m`` given (RULINGS 2026-09-09s
    (2)) an ELEVATED part's feet are dropped: only the GROUND parts carry
    feet into the plan, and ``emit/clusters`` reads that verdict straight
    off the plan."""
    parts = placed_parts(members, foot_band_m, foot_samples_max,
                         line_members, station_span_m, stations_max,
                         scatter_members, attrs=attrs)
    uf = _UnionFind(len(parts))
    edges: list[tuple[int, int]] = []
    # §B.2 (4) (issue #29): SCATTER pieces never reach the weld, the
    # broad / narrow ε-contact pass or the abutments — ``solid`` is the
    # rest, pid-addressed exactly as before (with no scatter member it IS
    # ``parts``, so every other airport partitions as it did)
    solid = [p for p in parts if not p.scatter]
    sid = np.array([p.pid for p in solid], dtype=np.int64)
    for a, b in _weld_pairs(solid, weld_mm).tolist():
        if uf.union(a, b) or parts[a].member == parts[b].member:
            edges.append((a, b))
    # 10i (1): an intra-PLACEMENT pair is never dropped for being joined
    # transitively — the seat's "one placement, one body" test reads the
    # edge list, and a spanning subset hides the touch.
    bp = _broad_pairs(solid, eps)
    if len(solid) != len(parts) and bp.shape[0]:
        bp = sid[bp]
    pend = [(int(a), int(b)) for a, b in bp.tolist()
            if uf.find(int(a)) != uf.find(int(b))
            or parts[int(a)].member == parts[int(b)].member]
    # ``pool`` (issue #362): every pending pair's verdict from the workers,
    # then this pass's own loop over the record (:func:`_narrow_replay`)
    ahead = narrow_ahead(pool, parts, pend, eps, budget, chunk_rows)
    if ahead is not None:
        found, unproved = _narrow_replay(parts, pend, ahead[0], ahead[1], chunk_rows, uf)
    else:
        found, unproved = _narrow_pass(parts, pend, eps, budget, chunk_rows, uf)
    edges.extend(found)
    # THE PIECE EDGES (§B.2 (4)): the scatter pieces' only contacts
    if len(solid) != len(parts):
        for a, b in _piece_edges(parts, piece_touch_m):
            uf.union(a, b)
            edges.append((a, b))
    # THE ABUTMENTS (owner RULINGS 2026-09-10ay; spec §17), read off the
    # SETTLED contact union-find so a pair already in one body is skipped.
    abut = _abutment_pairs(solid, anchor_of_member or [0] * len(members),
                           abutment_gap_m, abutment_extent_min_m,
                           abutment_spacing_m, uf) if anchor_of_member else []
    if elevated_base_m is not None and parts:
        # THE FEET travel in the plan for the GROUND parts only (RULINGS
        # 2026-09-09s (2)): an ELEVATED part never votes and never founds
        # a seat, so its feet would be dead weight in a 152 k-part plan
        # a LINE part keeps its stations whatever its base_y: it drapes
        # on its own ground, it never votes in a body (10bb, spec §16)
        parts = [p if (p.line or p.base_y <= elevated_base_m)
                 else _dc.replace(p, feet=np.zeros((0, 3), dtype=float))
                 for p in parts]
    return Partition(tuple(parts), tuple(sorted(set(edges))),
                     _pools(parts, len(members), pool_overlap_m),
                     uf.groups() if parts else 0, len(pend), unproved,
                     tuple(sorted({(min(a, b), max(a, b)) for a, b in abut})))


# ── THE INCREMENTAL EXTENSION (owner RULINGS 2026-09-11l (1); spec §11a) ──


@_dc.dataclass(frozen=True)
class BaseIndex:
    """What :func:`extend` needs to know about a partition it did not
    keep the geometry of: every part's 3-D box, which member and
    component it is, its line verdict and which contact COMPONENT it
    already belongs to.

    The full ``PlacedPart`` set of a real pack is the whole OBJ geometry
    placed (OTHH: 152 k parts), so it is NOT retained across a build.
    The boxes are (152 k × 48 B × 2 ≈ 15 MB) and they are enough to find
    the handful of neighbours an added member can touch; those
    neighbours' geometry is re-placed on demand from the resource cache,
    which is the same parse the load partition read."""

    box_lo: np.ndarray          # (n_parts, 3)
    box_hi: np.ndarray          # (n_parts, 3)
    member: np.ndarray          # (n_parts,) member index
    comp: np.ndarray            # (n_parts,) component index in the file
    line: np.ndarray            # (n_parts,) bool
    root: np.ndarray            # (n_parts,) contact-component id
    #: (n_parts,) bool — a SCATTER piece is never an extension's
    #: neighbour (§B.6 row 8); ``None`` on an index built before #29
    scatter: _t.Any = None


def base_index(part: Partition) -> BaseIndex:
    """``part``'s :class:`BaseIndex` — built while its geometry is still
    in hand, at the end of the LOAD partition."""
    n = len(part.parts)
    lo = np.zeros((n, 3)); hi = np.zeros((n, 3))
    mem = np.zeros(n, dtype=np.int64); cmp_ = np.zeros(n, dtype=np.int64)
    ln = np.zeros(n, dtype=bool)
    sc = np.zeros(n, dtype=bool)
    uf = _UnionFind(n)
    for a, b in part.contacts:
        uf.union(int(a), int(b))
    for p in part.parts:
        lo[p.pid] = p.box_min
        hi[p.pid] = p.box_max
        mem[p.pid] = p.member
        cmp_[p.pid] = p.comp
        ln[p.pid] = bool(p.line)
        sc[p.pid] = bool(p.scatter)
    root = np.array([uf.find(i) for i in range(n)], dtype=np.int64)
    return BaseIndex(lo, hi, mem, cmp_, ln, root, sc)


def _near_base(base: BaseIndex, flo: np.ndarray, fhi: np.ndarray, eps: float) -> set[int]:
    """The base part ids whose 3-D box comes within ``eps`` of one of the
    new boxes ``(flo, fhi)`` on every axis; a SCATTER base part is never
    one (§B.6 row 8).

    INDEXED (issue #362).  The test itself is the one :func:`extend`
    always made — ``base.box_lo - eps <= fhi`` and ``flo - eps <=
    base.box_hi`` on all three axes, the same floats compared the same way
    — but it was made against EVERY base box for each new part (OTHH:
    27,690 x 167,677 rows, 47 s).  A plan-box tree over the base hands each
    new part its CANDIDATES first: queried with the new box grown by
    ``2 eps + 1 mm``, so every box the test admits is a candidate (the
    test's reach is ``eps``; the slack is far above rounding), and the
    exact test then decides among them.  Same set, by construction."""
    import shapely
    tree = shapely.STRtree(shapely.box(base.box_lo[:, 0], base.box_lo[:, 2],
                                       base.box_hi[:, 0], base.box_hi[:, 2]))
    pad = 2.0 * abs(eps) + 1e-3
    qi, bi = tree.query(shapely.box(flo[:, 0] - pad, flo[:, 2] - pad,
                                    fhi[:, 0] + pad, fhi[:, 2] + pad))
    if bi.size == 0:
        return set()
    m = ((base.box_lo[bi] - eps <= fhi[qi]) & (flo[qi] - eps <= base.box_hi[bi])).all(axis=1)
    if getattr(base, "scatter", None) is not None:
        m &= ~base.scatter[bi]
    return set(np.unique(bi[m]).tolist())


@_dc.dataclass(frozen=True)
class Extension:
    """What :func:`extend` adds: the new parts (global pids), the edges
    and abutments they bring, and the recomputed structure count."""

    parts: tuple[PlacedPart, ...]
    contacts: tuple[tuple[int, int], ...]
    abutments: tuple[tuple[int, int], ...]
    structures: int
    pairs_tested: int
    pairs_unproved: int
    neighbours: int


def extend(base: BaseIndex, base_members: _t.Sequence[MemberGeometry],
           new_members: _t.Sequence[MemberGeometry],
           eps: float, weld_mm: float, budget: int, chunk_rows: int,
           foot_band_m: float = 1.0, foot_samples_max: int = 4,
           elevated_base_m: float | None = None,
           line_members: _t.Collection[int] = (),
           station_span_m: float = 0.0, stations_max: int = 0,
           anchor_of_member: _t.Sequence[int] = (),
           abutment_gap_m: float = 0.0, abutment_extent_min_m: float = 0.0,
           abutment_spacing_m: float = 0.0) -> Extension:
    """Partition ``new_members`` INTO an existing reading (module doc).

    The new members' parts and feet are computed exactly as
    :func:`partition` computes them; their ε-contacts and abutments are
    sought ONLY against the parts whose boxes come within ``eps`` of one
    of them — a spatial query over ``base``'s boxes, not a repartition.
    Every base–base edge already stands, so a pair of two base parts is
    never re-tested; the union-find is seeded with ``base.root`` so a new
    pair already joined THROUGH the base is skipped exactly as the whole
    pass would skip it.

    ``anchor_of_member`` covers base members first, then the new ones
    (the caller's own numbering).  ``line_members`` indexes ``new_members``.
    """
    n_base_parts = int(base.box_lo.shape[0])
    n_base_members = len(base_members)
    fresh = placed_parts(new_members, foot_band_m, foot_samples_max,
                         line_members, station_span_m, stations_max)
    if not fresh:
        return Extension((), (), (), int(np.unique(base.root).size) if n_base_parts else 0,
                         0, 0, 0)
    # ── the neighbourhood: base parts within ε of a new part's box ──────
    flo = np.array([p.box_min for p in fresh])
    fhi = np.array([p.box_max for p in fresh])
    near = _near_base(base, flo, fhi, eps) if n_base_parts else set()
    # ── re-place just those members' geometry from the resource cache ──
    by_member: dict[int, list[int]] = {}
    for pid in sorted(near):
        by_member.setdefault(int(base.member[pid]), []).append(pid)
    nb: list[PlacedPart] = []
    nb_global: list[int] = []
    nb_member: list[int] = []
    for mi, pids in by_member.items():
        # ONLY the components within reach, and for the contact passes
        # alone (issue #362): a neighbour is a terminal of thousands of
        # components of which a plate touches a handful, and re-placing
        # the whole member with its feet and outlines — which nothing
        # here reads (the feet are zeroed below, the rings never leave) —
        # was the cost of the extension.  Each component is placed
        # independently of its siblings, so these are the same parts.
        o, geom, comps = base_members[mi]
        want = {int(base.comp[pid]) for pid in pids}
        got = {p.comp: p for p in placed_parts(
            [(o, geom, [(ci, c) for ci, c in comps if ci in want])],
            foot_band_m, 1, contact_only=True)}
        for pid in pids:
            p = got.get(int(base.comp[pid]))
            if p is None:
                continue
            nb.append(_dc.replace(p, pid=len(nb), member=mi,
                                  line=bool(base.line[pid]),
                                  feet=np.zeros((0, 3), dtype=float)))
            nb_global.append(pid)
            nb_member.append(mi)
    # local pids 0..L-1: the neighbours first, then the new parts
    local: list[PlacedPart] = []
    local_member: list[int] = []          # local member index per local part
    member_ix: dict[int, int] = {}
    for p, mi in zip(nb, nb_member):
        li = member_ix.setdefault(mi, len(member_ix))
        local.append(_dc.replace(p, pid=len(local), member=li))
        local_member.append(li)
    n_nb = len(local)
    for p in fresh:
        li = member_ix.setdefault(n_base_members + p.member, len(member_ix))
        local.append(_dc.replace(p, pid=len(local), member=li))
        local_member.append(li)
    globals_of = list(nb_global) + [n_base_parts + p.pid for p in fresh]
    is_new = np.array([i >= n_nb for i in range(len(local))])
    # the union-find is seeded with the base's own components so a pair
    # already joined THROUGH the base is skipped, as the whole pass skips it
    uf = _UnionFind(len(local))
    seed: dict[int, int] = {}
    for li in range(n_nb):
        r = int(base.root[globals_of[li]])
        if r in seed:
            uf.union(seed[r], li)
        else:
            seed[r] = li
    edges: list[tuple[int, int]] = []

    def _keep(a: int, b: int) -> bool:
        return bool(is_new[a] or is_new[b])

    for a, b in _weld_pairs(local, weld_mm).tolist():
        a, b = int(a), int(b)
        if not _keep(a, b):
            continue
        if uf.union(a, b) or local[a].member == local[b].member:
            edges.append((a, b))
    pend = [(int(a), int(b)) for a, b in _broad_pairs(local, eps).tolist()
            if _keep(int(a), int(b))
            and (uf.find(int(a)) != uf.find(int(b))
                 or local[int(a)].member == local[int(b)].member)]
    found, unproved = _narrow_pass(local, pend, eps, budget, chunk_rows, uf)
    edges.extend(found)
    abut: list[tuple[int, int]] = []
    if anchor_of_member:
        anc_local = [0] * len(member_ix)
        for gi, li in member_ix.items():
            anc_local[li] = int(anchor_of_member[gi])
        abut = [(a, b) for a, b in
                _abutment_pairs(local, anc_local, abutment_gap_m,
                                abutment_extent_min_m, abutment_spacing_m, uf)
                if _keep(a, b)]
    out_parts = [_dc.replace(p, pid=n_base_parts + p.pid,
                             member=n_base_members + p.member) for p in fresh]
    if elevated_base_m is not None:
        out_parts = [p if (p.line or p.base_y <= elevated_base_m)
                     else _dc.replace(p, feet=np.zeros((0, 3), dtype=float))
                     for p in out_parts]
    # the structure count over base ∪ new
    total = n_base_parts + len(out_parts)
    uf2 = _UnionFind(total)
    for i in range(n_base_parts):
        uf2.union(i, int(base.root[i]))
    for a, b in edges:
        uf2.union(globals_of[a], globals_of[b])
    return Extension(tuple(out_parts),
                     tuple(sorted({(min(globals_of[a], globals_of[b]),
                                    max(globals_of[a], globals_of[b]))
                                   for a, b in edges})),
                     tuple(sorted({(min(globals_of[a], globals_of[b]),
                                    max(globals_of[a], globals_of[b]))
                                   for a, b in abut})),
                     uf2.groups(), len(pend), unproved, n_nb)
