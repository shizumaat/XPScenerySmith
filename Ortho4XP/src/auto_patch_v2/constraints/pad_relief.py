"""THE PAD'S RELIEF TARGET — one derivation (owner RULINGS 2026-09-11j;
spec ``object-placement-spec.md`` §11a (2)).

X-Plane drapes a whole OBJ8 body at ONE anchor.  A body whose
ground-contact feet are authored at different ``y`` therefore cannot
stand on a flat pad: whatever the terrain does between two feet, the
object does not follow it, and the difference is the gap the eye reads.
The fix is not a different grouping — LEMD38's canopy modules are nine
column feet authored 2.63 m apart inside ONE placement, no abutment
anywhere — it is a per-foot TARGET on the pad:

    surface(foot) = level + (y_foot - y_zero)

``level`` stays the pad law's own (10l apron-edge, pads by proximity,
10ag skirt): a pad with a relief target is still ONE pad entity with ONE
level, and every consumer that reads its polygon, contacts, rim or level
is unchanged (§11a (4)).  Only the rows that price the pad's SURFACE read
the offsets, and they price flatness on the LEVEL plane — the offset
subtracted from each foot — so a flat-footed body asks for exactly
today's flat pad and the machinery below is the identity for it.

**PAVEMENT IS SENIOR** (§11a (2), 09af-1: "the object goes to the terrain
there").  A foot standing on apron or taxiway takes NO relief row: the
pavement law owns that surface, the body then anchors at its low-side
foot as §9 already says, and the residual is reported rather than graded
away.

**AND SENIORITY IS BY VERTEX, NOT ONLY BY FOOT** (owner RULINGS
2026-09-12u, spec §30 (2)).  Until 12u the test was applied to the FOOT
alone, so a foot standing on the pad a metre inside its rim still handed
its authored ``y`` to the rim vertices within ``relief_radius_m`` (12 m)
— and those rim vertices are the APRON's own (identity is the weld,
09-01g).  At LEMD T4S that gave apron vertices a −2.20 m target: the
pavement law owns them and no relief may be authored onto them.  A pad
vertex SHARED with airside pavement therefore takes offset 0 and keeps
the pad's level, whatever foot is nearest.  The population is
the pavement faces this module already reads
(``pads._pavement_geoms``, the ONE derivation of "a pavement face"),
narrowed to the AIRSIDE side by ``law.tables.role_side`` — the same
population ``no_step.pad_contacts`` calls a pad's contacts.  A GROUNDSIDE
face's shared vertex is NOT senior here: 09-01g leaves it the lot's, and
§28 is where a groundside frontage is stated.

**AND THE JETWAY GROUND STAYS PAVEMENT** (issue #802).  A terminal pad
that grows over its jetways (owner RULINGS 2026-10-16b (1)) takes the
stand apron under them into the pad, so the faces above stop being
pavement — but the ground is the apron's: the seniority above holds on
it (``PlanarMap.jetway_ground``, derived once where the pad grows).
MEASURED OTHH B6 (app 1.0.399): a ``Terminal_Base`` foot authored
5.58 m under its group's zero, beside the tunnel ramps under the
jetways, stood on apron in 1.0.398 and founded no target; under the
grown pad it founded a -5.579 m relief target that the census read as
a 5.58 m ``plane_gradient``.

**AND A VERTEX ANOTHER LAW LEVELS TAKES NONE** (owner ruling 2026-11-04
on issue #1855, "1855: yes").  A pad vertex a GROUNDSIDE road or
parking / lot face shares, and a HELD block's frontage-hold contact or
datum column (``platform.hold_sets``), is levelled by that other law —
the road's join, the hold's hard row — never by the plate.  An offset
there is a relief the solve cannot build, and because the plate prices
it RELATIVE to every other vertex (``Diff.rel``), the whole plate
follows the fixed vertex flat while the sidecar still publishes the
offset.  MEASURED VHHH ``building40``: 24 offsets 0.62..2.24 m published,
the pad emitted flat at 7.29..7.32 m, a 1.43 m census ``within_shape``
row; ``--why-from`` on v11564 bound it through a ``service_road`` /
``parking_lot`` vertex and a frontage-hold contact.  Such a vertex takes
offset 0, in the rows and the sidecar alike (one derivation, here).

**AND A FOOT A STOREY OFF ITS GROUP'S ZERO IS ON ANOTHER FLOOR** (#1905,
the split-level law of 2026-11-05: "an upper floor is never a ground
level").  A foot authored at least ``[building_pad] low_level_min_step_m``
(one storey) above or below its group's zero stands on a floor of the
building, not on the ground the pad carries; it founds no target (a
storey down is the lower level's, ``planar/low_level``).  MEASURED SBSP
``building58``: groups straddling the terminal's storeys published
+5.07 / +6.53 m targets the pad's 1 % ceiling cannot build -- emitted flat
at 793.0 m, read by the census as 5-6.5 m ``within_shape`` / ``pad_flat``
rows; ``building67`` +7.67 m likewise.

**NEAREST FOOT, NEVER INTERPOLATED.**  A pad vertex takes the target of
the nearest foot within ``[placement] relief_radius_m`` and otherwise
keeps the level.  Two feet 40 m apart say nothing about the ground
between them; interpolating would invent a slope the object never
authored.

Reads the planar map, the law and ``Airport.groups`` (``planar/group.py``,
the ONE grouping derivation).  No mesh, no environment.
"""
from __future__ import annotations

from shapely.geometry import Point
from shapely.strtree import STRtree

from ..geom import exact
from ..geom.pad_base_slope import SlopeField, has_bases, sloped_pads
from ..law import Law
from ..law.tables import role_side
from ..model.airport import Airport
from ..model.planar import PlanarMap

__all__ = ["relief_radius_m", "pad_relief_offsets", "pad_slope_offsets",
           "pad_slope_pair_caps"]


def relief_radius_m(law: Law) -> float:
    """``[placement] relief_radius_m`` — ONE derivation site.  0 disarms
    the relief target (every pad targets flat, the pre-11j law)."""
    return float(law.tables.structures.placement.relief_radius_m)


def _jetway_ground(planar: PlanarMap) -> list:
    """``PlanarMap.jetway_ground`` as polygons (empty on a map without it)."""
    from shapely.geometry import Polygon
    out = []
    for ring in getattr(planar, "jetway_ground", ()) or ():
        if len(ring) >= 3:
            g = Polygon(ring)
            out.append(g if g.is_valid else g.buffer(0.0))
    return out


def _otherwise_levelled(planar: PlanarMap, law: Law) -> set[int]:
    """The pad vertices whose level another law fixes (module doc, #1855):
    every vertex of a GROUNDSIDE pavement face (a road, a parking / lot
    face — its mapped ribbons included: the join levels them too) and
    every held block's frontage-hold contact and datum column."""
    if not getattr(planar, "faces", None):
        return set()                     # a map with no faces levels nothing
    from ..law.tables import is_rigid_role, pavement_roles
    from .platform import hold_sets
    ground = {r for r in pavement_roles(law)
              if not is_rigid_role(law, r) and role_side(law, r) == "groundside"}
    out: set[int] = set()
    for f in planar.faces.values():
        if f.role in ground:
            for ring in (f.ring, *f.holes):
                out.update(planar.ring_vertices(ring))
    for _ref, dv, weld, _n, _r in hold_sets(planar, law):
        out.update(weld)
        out.add(dv)
    return out


def _sloped_groups(planar: PlanarMap, law: Law, airport: Airport | None
                   ) -> dict[str, tuple[SlopeField, set[int]]]:
    """``{pad ref: (its authored plane, every vertex of the ref)}`` over the
    pads ``geom/pad_base_slope.sloped_pads`` reads as sloped — the ONE
    grouping :func:`pad_slope_offsets` and :func:`pad_slope_pair_caps`
    read."""
    from .pads import _pad_polys  # one derivation
    if not has_bases(airport) or float(
            law.tables.structures.base_profile.sloped_pad_rms_m) <= 0.0:
        return {}
    pads = _pad_polys(planar, law)
    fields = sloped_pads([(ref, poly) for _f, ref, _g, poly in pads], airport, law)
    out: dict[str, tuple[SlopeField, set[int]]] = {}
    for _fid, ref, group, _poly in pads:
        f = fields.get(str(ref))
        if f is not None:
            out.setdefault(str(ref), (f, set()))[1].update(group)
    return out


def pad_slope_offsets(planar: PlanarMap, law: Law, airport: Airport | None
                      ) -> dict[int, float]:
    """THE SLOPED BASE'S PLANE (owner RULINGS 2026-11-19o (1); #2184):
    ``vertex -> metres the pad's authored base plane stands there above
    its value at the member's origin``, over EVERY vertex of a pad
    ``geom/pad_base_slope.sloped_pads`` reads as sloped — its rim shared
    with the pavement included.

    UNLIKE the per-foot relief below this IS one plane, so it is no demand
    a surface cannot build (12u's objection was a per-foot target dragged
    onto an apron vertex): the plate's TARGET and its HARD 1 % CEILING
    both read it (``pads._pad_rows``), so "the 09c 1 % allowance measured
    from that plane" is exactly the ceiling's own sentence on the level
    plane, and the pavement shared along the rim takes the pad's slope
    where its own caps allow — the apron grading into it."""
    out: dict[int, float] = {}
    for f, vs in _sloped_groups(planar, law, airport).values():
        for v in vs:
            x, y = planar.vertices[v].xy
            out[v] = f.offset(x, y)
    return out


def pad_slope_feet(planar: PlanarMap, law: Law, airport: Airport | None
                   ) -> dict[str, SlopeField]:
    """``{pad ref: its plane}`` of the pads a fixed-on-ground body founds
    (#2274): the pad's plane keeps that body's feet (``SlopeField.feet``)."""
    return {ref: f for ref, (f, _vs) in _sloped_groups(planar, law, airport).items()
            if f.feet}


def pad_slope_pair_caps(planar: PlanarMap, law: Law, airport: Airport | None
                        ) -> dict[tuple[int, int], float]:
    """THE APRON CAP YIELDS TO THE AUTHORED SLOPE UNDER THE OBJECT (owner
    RULINGS 2026-11-19q (1), #2184; the pair-lift mechanism of the 11-05a
    taxi route exception, ``taxi_route_yield.route_pair_caps``):
    ``(a, b)`` (``a < b``) -> the grade the authored plane runs along that
    pair, for every pair of vertices of ONE sloped pad — its footprint and
    the rim it shares with the apron (its weld), nothing beyond.  The
    apron's within-shape rows on such a pair are hard at
    ``max(apron cap, this)``; the plane's magnitude is already capped at
    ``[common] pavement_max_grade`` (``pad_base_slope._member_field``).
    The census reads the same pairs off the sidecar ``pad_relief`` plane
    (``tools/check_grade._planar_relief``), the verify through
    ``verify/pads.sloped_plane_offsets``."""
    out: dict[tuple[int, int], float] = {}
    for f, vs in _sloped_groups(planar, law, airport).values():
        pts = sorted((v, planar.vertices[v].xy) for v in vs)
        for i, (a, pa) in enumerate(pts):
            oa = f.offset(*pa)
            for b, pb in pts[i + 1:]:
                d = exact.hypot(pa[0] - pb[0], pa[1] - pb[1])
                if d > 0.0:
                    g = abs(oa - f.offset(*pb)) / d
                    if g > 0.0:
                        out[(a, b)] = max(g, out.get((a, b), 0.0))
    return out


def pad_relief_offsets(planar: PlanarMap, law: Law, airport: Airport
                       ) -> dict[int, float]:
    """``vertex -> the metres the terrain there stands above the pad's
    LEVEL`` (module doc), with a SLOPED base's plane
    (:func:`pad_slope_offsets`, 19o) in place of the per-foot read on the
    pads it covers.  Empty where the law is disarmed, where no pack
    was read, or where no group's feet fall on a pad.

    Only vertices of RIGID (pad) faces are ever returned: the relief
    target is the pad law's, and nothing outside a pad carries it.
    """
    out = _foot_offsets(planar, law, airport)
    out.update(pad_slope_offsets(planar, law, airport))
    return out


def _foot_offsets(planar: PlanarMap, law: Law, airport: Airport
                  ) -> dict[int, float]:
    """The per-FOOT relief target (module doc, 11j / 12u / #1855 / #1905)."""
    radius = relief_radius_m(law)
    groups = getattr(airport, "groups", None)
    if radius <= 0.0 or groups is None or not getattr(groups, "groups", ()):
        return {}
    from .pads import _pad_polys, _pavement_geoms  # one derivation of both
    pads = _pad_polys(planar, law)
    if not pads:
        return {}
    # §46 (9) census row 7: the same INPUT feet as ``foot_rows``
    to_xy = airport.frame.entry()
    # PAVEMENT IS SENIOR: a foot standing on pavement founds no target,
    # AND (12u, §30 (2)) a pad vertex the AIRSIDE pavement shares takes
    # none either — one read of the one derivation, `_pavement_geoms`.
    geoms = _pavement_geoms(planar, law)
    jetway = _jetway_ground(planar)
    pav = [poly for _role, _vs, poly in geoms] + jetway
    pav_tree = STRtree(pav) if pav else None
    senior: set[int] = set()
    for role, vs, _poly in geoms:
        if role_side(law, role) == "airside":
            senior |= vs
    senior |= _otherwise_levelled(planar, law)
    if jetway:
        jt = STRtree(jetway)
        senior |= {v for _f, _r, group, _p in pads for v in group
                   if any(jetway[int(j)].covers(Point(planar.vertices[v].xy))
                          for j in jt.query(Point(planar.vertices[v].xy)))}

    #: every group's feet in the frame, with the metres above its own zero
    #: -- less a storey (module doc)
    storey = float(law.tables.structures.building_pad.low_level_min_step_m)
    feet: list[tuple[float, float, float]] = []
    for g in groups.groups:
        if not g.feet:
            continue
        if g.infeasible:
            # §11 (4): an INFEASIBLE group's pad is NOT adapted.  The
            # terrain cannot carry its authored relief and stay lawful,
            # so the body anchors at its low-side foot (§9) and the
            # residual is REPORTED — measured at LEMD, without this gate
            # the published targets reached +35.53 / -14.51 m, which is
            # not a relief profile but a body whose "feet" are vertices
            # up its own structure.  The group keeps today's flat pad.
            continue
        for f in g.feet:
            off = float(f.y) - float(g.y_zero)
            if storey > 0.0 and abs(off) >= storey:
                continue
            x, y = to_xy(f.lon, f.lat)
            feet.append((x, y, off))
    if not feet:
        return {}
    pts = [Point(x, y) for x, y, _o in feet]
    if pav_tree is not None:
        on_pavement = set()
        for i, p in enumerate(pts):
            for j in pav_tree.query(p):
                if pav[int(j)].covers(p):
                    on_pavement.add(i)
                    break
        keep = [i for i in range(len(feet)) if i not in on_pavement]
    else:
        keep = list(range(len(feet)))
    if not keep:
        return {}
    foot_pts = [pts[i] for i in keep]
    foot_off = [feet[i][2] for i in keep]
    tree = STRtree(foot_pts)

    vw_xy = {v: vx.xy for v, vx in planar.vertices.items()}
    out: dict[int, float] = {}
    r2 = radius * radius
    for _fid, _ref, group, poly in pads:
        for v in group:
            if v in out or v in senior:
                continue
            x, y = vw_xy[v]
            pt = Point(x, y)
            best = None
            best_d2 = r2
            for j in tree.query(pt.buffer(radius)):
                fx, fy = foot_pts[int(j)].x, foot_pts[int(j)].y
                d2 = exact.sq(fx - x) + exact.sq(fy - y)
                if d2 <= best_d2:
                    best_d2 = d2
                    best = int(j)
            if best is not None and abs(foot_off[best]) > 0.0:
                out[v] = float(foot_off[best])
    return out


