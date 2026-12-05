"""§28 THE GROUNDSIDE FRONTAGE TAKES THE PAD'S EDGE LEVEL (owner RULINGS
2026-09-11ai-1 -> 2026-09-12r, verbatim: "Grade frontages only" — keep the
one plateau; extend the frontage law so parking and service-road faces
meet the pad at its level; spec ``auto-patch-v2/design-surface-spec.md``
§28).

The reading (11ah/11ai): LEMD ``building4`` is ONE flat plateau (132,884 m²
after §25) and its car-park and service-road neighbours TERRACE against it —
measured again on the shipped 1.0.321 patch, ``pav124`` stands 0.71-1.50 m
away and 1.14-3.03 m ABOVE the pad over 20 vertices, ``route6`` +0.38.  The
apron joints have been 0.00 since 11af and §27 made ``pav137`` / ``pav146``
apron, so what is left is exactly the groundside frontage.  The owner chose
"grade frontages only": the plateau stays and the neighbours meet it.

THIS IS §20's FRONTAGE RULE, READ THE OTHER WAY.  A pad fronts a pavement
face by IDENTITY (a shared rim vertex, 09-01g) or by PROXIMITY (edges within
``[design] pad_frontage_m``, owner RULINGS 2026-09-10ax (1)) — the relation
is ``constraints.pads._pad_polys`` + ``frontage_radius_m``, and §28 asks the
REVERSE question of that SAME relation, so the two directions can never
disagree about what fronts what.  Only the FOLLOWER changes sides: under §20
the pad follows its apron; here the groundside face follows the pad, and the
PAD'S LEVEL IS UNCHANGED (§28 (2) — airside is king, and a groundside
neighbour never pulls a pad).

It lives apart from ``constraints/pads.py`` only because that file stands at
764 lines against the 1,000-line ceiling ``tests/auto_patch_v2/test_model.py``
enforces (the §27 precedent, ``classify/airside_edge.py``).  Every geometric
predicate it uses is imported from there: there is ONE derivation of a pad's
polygon, ONE of the frontage radius, and ONE of the groundside pavement roles
(``constraints/groundside.groundside_face_roles``).
"""
from __future__ import annotations

import statistics
import typing as _t

from shapely.geometry import Point, Polygon
from shapely.strtree import STRtree

from ..geom import exact
from ..law import Law
from ..law.tables import pavement_roles, role_side
from ..model.airport import Airport
from ..model.constraints import Linear, Row, Source
from ..model.map_memo import per_map
from ..model.planar import BEYOND, PlanarMap, is_bank_ref, pad_base_ref
from .groundside import groundside_face_roles
from .pads import (_pad_polys, _two_sided, design_law, frontage_radius_m,
                   pad_frontage, pad_fronts_airside, rigid_roles)
from .precedence import view

__all__ = ["GEN_GS", "GS_LEVEL_RULING", "GS_LEVEL_JUNIOR_RULING",
           "STATS", "frontage_step_max_m", "pair_dem_step_m",
           "pad_airside_frontage", "pad_area_weighted_dem",
           "groundside_frontage", "groundside_frontage_level",
           "HELD_PAIRS", "held_terrace_pairs"]

#: THE GENERATOR'S OWN STATISTICS, published beside its row count by
#: ``constraints.build`` as ``groundside_frontage_level.<key>`` — the
#: design report's "frontage pairs held as terraces" line (§28 (6)).
STATS: dict[str, dict[str, int]] = {}

#: §28 (6)'s HELD PAIRS AS DATA (issue #264, CYXY 60.7137823, -135.0763504):
#: per planar map, ``{(groundside face id, pad face id)}`` — every pad|face
#: pair :func:`groundside_frontage` DROPPED as a hillside terrace, published
#: from the ONE derivation so the fallback cap (``constraints/pavement_cap``)
#: reads the same population and never welds a held pair back together
#: (``held_terrace_pairs``).  Held through ``model.map_memo.per_map``: an
#: entry is read only by its own map (a weak reference, never a bare
#: ``id`` a later map can reuse) and leaves with it, so the store holds no
#: more entries than there are live maps (issue #412).  A replay that drops
#: the §28 generator re-derives it rather than reading a stale set.
HELD_PAIRS: dict[int, tuple[_t.Any, dict]] = {}
#: the key of a map's held pairs in its :data:`HELD_PAIRS` memo
_HELD = "held_pairs"
#: the key of the LAND SIDES held only because they lie beyond any aircraft
#: (11-10a (5)): ``{face id: [(pad id, pad ref, 0.0, front, pad rim)]}``,
#: the frontage relation's own shape -- they step DOWN from the pad, never up
_DOWN = "held_down"

#: THE §28 FAMILY.  Its own generator name, so ``DesignReport.families`` and
#: ``tools/v2_why_solve`` name the PAD holding a lot's edge rather than the pad
#: generator at large, and a JUNIOR frontage's miss is a REPORTED residual
#: (§28 (1): "the step is reported at the junior edge").
GEN_GS = "groundside_frontage"
#: THE SENIOR PAD's head — the pad with the LARGEST contact (§28 (1)).
#: Named by ``[design] pad_flat_rulings`` (the pad's own plane weight, an
#: order above the law's, so the frontage is MET and the face grades away
#: from it at its own cap) and by ``one_way_rulings`` (the face follows the
#: pad and never pulls it).
GS_LEVEL_RULING = "structures.building_pad groundside_frontage"
#: THE SAME ROW against a JUNIOR pad, at the LAW's own weight: where the
#: face cannot grade between two pads under its own cap the senior sets the
#: level and THIS row's residual is the reported junior-edge step.  Named by
#: ``one_way_rulings``, NOT by ``pad_flat_rulings``.
GS_LEVEL_JUNIOR_RULING = "structures.building_pad groundside_frontage junior"

#: THE LEADER IS THE PAD'S NEAREST RIM, WITH NO MIN BAND — and the reason is
#: the one that made the band necessary for §20.  10y arm B rejected the
#: pavement's NEAREST own vertex as a PAD's leader because it stood a metre
#: from the pad and ALREADY CARRIED THE PAD'S OWN PULL, so the row read the
#: pad's value back.  Here the leader is a PAD vertex and the follower a
#: groundside one: the pad is a near-rigid plate (``pads.pad_flats``) under a
#: hard 1 % tilt ceiling whose own level comes from its APRON frontage (§20),
#: and this row is ONE-WAY, so ``solve/design`` strips the pad's columns out
#: of the matrix entirely — there is no pull to read back.  A band would only
#: trade the pad's EDGE level, which is what the ruling names, for its level
#: ten metres inboard.
_GS_LEADER_K = 8


def frontage_step_max_m(law: Law) -> float:
    """``[design] frontage_step_max_m`` — §28 (6)'s PER-PAIR DEM-step
    bound (owner RULINGS 2026-09-13o/13p).  ONE derivation site; a law
    value, never a literal here — the sibling of ``pad_frontage_m``, the
    radius of the same relation, and read the same way.

    IT IS A LAW KEY AND NOT A ``classify/rules.toml [lot]`` ONE (the
    brief's placement), because ``constraints`` MAY NOT IMPORT
    ``classify``: the layering is law <- model <- solve <- emit with
    ``constraints`` reading ``geom`` / ``law`` / ``model`` alone, and
    ``tests/auto_patch_v2/test_model.py::test_dependency_direction``
    enforces it by name.  §27's ``[lot] airside_edge_min_m`` is a
    classify key because CLASSIFY reads it; this one is read by a
    generator."""
    return float(design_law(law).frontage_step_max_m)


def _median_dem(planar: PlanarMap, vs: _t.Iterable[int]) -> float | None:
    """The median ``Vertex.dem_z`` over a vertex set, or ``None`` where no
    vertex in it carries a DEM sample.

    THE DEM IS THE PLANAR MAP'S OWN SAMPLE (``Vertex.dem_z``, the
    production DEM + insets taken once at map build), never a second
    reader: ``airport.dem.z`` would resample the same raster at the same
    points and a lane-private path is the census-wrapper defect."""
    z = [float(planar.vertices[v].dem_z) for v in vs
         if planar.vertices[v].dem_z is not None]
    return statistics.median(z) if z else None


def pad_airside_frontage(planar: PlanarMap, law: Law, pad_id: int,
                         rel: dict[int, dict[str, list[int]]] | None = None
                         ) -> list[int]:
    """THE PAD'S AIRSIDE-FRONTAGE VERTICES — the vertices §20 seats the
    pad on (owner RULINGS 2026-09-18c (1), verbatim: "Building pads are
    seated based on their airside frontage, then we leave a gap").

    It is ``constraints.pads.pad_frontage``'s OWN output — §20's contacts,
    from the ONE derivation ``pads._fronting`` — restricted to the roles
    whose ``role_side`` is ``airside``.  Never a second relation: §28 asks
    the reverse question of the same relation (module docstring), so the
    datum §28 (6) measures a step against is the very set §20 levels the
    pad to, and the two directions cannot disagree about where a pad sits.

    Empty for a pad that fronts nothing airside — ``pad_fronts_airside``
    excludes such a pad from the §28 relation entirely (§28 (2)), and
    :func:`pair_dem_step_m` falls back to
    :func:`pad_area_weighted_dem` for any pad whose airside frontage
    carries no DEM sample at all."""
    if rel is None:
        rel = pad_frontage(planar, law)
    return sorted({v for role, contacts in rel.get(pad_id, {}).items()
                   if role_side(law, role) == "airside" for v in contacts})


def _unit_outline(planar: PlanarMap, pad_poly: Polygon,
                  pad_rim: _t.Iterable[int]) -> tuple[Polygon, list[int]]:
    """THE PAD'S OWN OUTLINE IS ITS UNIT'S (owner RULINGS 2026-09-29n (3),
    issue #91): a unit pad is a PLATFORM (``ref``) inside a COLLAR
    (``ref#collar``, ``model.planar.COLLAR_SUFFIX``), and a collar face is
    an ANNULUS — its triangulation keeps only the triangles whose centroid
    falls in the ring, so which ones survive is the arrangement's
    re-noding (measured on the ``v2frontagestep`` twin: 701.614 against
    702.000 between two notings of one pad).  When the rim is a collar's,
    the outline is the union of every face of the unit (platform ∪
    collar) and the rim every vertex of it; otherwise both pass through."""
    rim = list(pad_rim)
    bases = set()
    for v in rim:
        for q in planar.vertices[v].incident_faces:
            f = planar.faces.get(q)
            if f is not None and is_bank_ref(f.ref):
                bases.add(pad_base_ref(f.ref))
    if len(bases) != 1:
        return pad_poly, rim
    base = next(iter(bases))
    from shapely.ops import unary_union
    polys, vs = [], set(rim)
    for f in planar.faces.values():
        if pad_base_ref(f.ref) != base:
            continue
        ring = planar.ring_vertices(f.ring)
        holes = [planar.ring_vertices(h) for h in (f.holes or ())]
        vs.update(ring)
        for h in holes:
            vs.update(h)
        try:
            polys.append(Polygon([planar.vertices[v].xy for v in ring],
                                 [[planar.vertices[v].xy for v in h] for h in holes]))
        except (ValueError, TypeError):
            return pad_poly, rim
    u = unary_union(polys) if polys else None
    if not isinstance(u, Polygon) or u.is_empty:
        return pad_poly, rim
    return u, sorted(vs)


def pad_area_weighted_dem(planar: PlanarMap, pad_poly: Polygon,
                          pad_rim: _t.Iterable[int]) -> float | None:
    """§28 (6)'s FALLBACK DATUM for a pad with no readable airside
    frontage (owner RULINGS 2026-09-18c (1)): an AREA-WEIGHTED DEM over
    the pad's OWN OUTLINE.

    The outline is triangulated and each triangle contributes its area
    times the mean ``dem_z`` of its three corners — which are the pad's
    own rim vertices, so this samples THE PLANAR MAP'S OWN DEM and never
    a second reader.  Area weighting, not a rim median: a rim median
    counts vertices, and a hillside pad's vertex DENSITY is the
    arrangement's business (``dba32406``), while its AREA is not."""
    from shapely.ops import triangulate
    pad_poly, pad_rim = _unit_outline(planar, pad_poly, pad_rim)
    z_at: dict[tuple[float, float], float] = {}
    for v in pad_rim:
        dz = planar.vertices[v].dem_z
        if dz is not None:
            x, y = planar.vertices[v].xy
            z_at[(round(x, 6), round(y, 6))] = float(dz)
    if not z_at or pad_poly.is_empty:
        return None
    num = den = 0.0
    for tri in triangulate(pad_poly):
        if not pad_poly.contains(tri.centroid):
            continue
        zs = [z_at.get((round(x, 6), round(y, 6)))
              for x, y in list(tri.exterior.coords)[:3]]
        if any(z is None for z in zs):
            continue
        num += tri.area * (sum(zs) / 3.0)
        den += tri.area
    return None if den <= 0.0 else num / den


def pair_dem_step_m(planar: PlanarMap, law: Law, front: _t.Iterable[int],
                    pad_id: int, pad_poly: Polygon,
                    pad_rim: _t.Iterable[int],
                    rel: dict[int, dict[str, list[int]]] | None = None
                    ) -> float | None:
    """§28 (6)'s QUANTITY for one pad-face pair: the median over the
    face's frontage vertices of ``dem_z(vertex)`` minus THE PAD'S OWN
    DATUM — the median ``dem_z`` over its AIRSIDE-FRONTAGE vertices
    (:func:`pad_airside_frontage`).  ``None`` where the frontage side has
    no DEM sample (planar invariant I7 says it always does; a missing one
    NEVER disarms — a pair is graded unless it is MEASURED to be a
    hillside).

    THE PAD IS SEATED ON ITS AIRSIDE FRONTAGE, so that IS its level
    (owner RULINGS 2026-09-18c (1), answering Q CYXY-2a with option C).
    The quantity used to be read off the pad's RIM-VERTEX median, and
    that is exactly what broke: since ``dba32406`` (§16g (10) (12) (1)
    (c), one cutter and it is the arrangement's) the ARRANGEMENT trims a
    pad face, and at CYXY it trimmed the DOWNHILL rim vertices off both
    hillside pads — ``building9`` 40 → 26 rim vertices, ``building10``
    22 → 14 / 750.8 → 442.9 m² — which raised the rim median ~2.9 m and
    collapsed the step from +3.76 / +3.43 to +0.861 / +0.915, arming two
    pairs 13o had ruled TERRACES (``docs/findings/beta2-CYXY-2-3-mechanism.md``).
    The airside frontage is not the arrangement's to trim in that way:
    it is §20's own contact set, the pad's seat.

    IT IS STILL DEM-VS-DEM, and that is still a DEVIATION from 13o's
    text, reported not decided here: 13o's medians are against the pad's
    SOLVED level, which no generator can read — the level is what §20's
    rows produce, three lag rounds later.  What this reads is the DEM
    under the seat §20 will level the pad to, which is the nearest thing
    a generator has to that level.

    FALLBACK (owner 2026-09-18c (1)): a pad whose airside frontage
    carries no DEM sample takes :func:`pad_area_weighted_dem` over its
    own outline instead.  A pad with no airside frontage at all never
    reaches here — §28 (2) drops it from the relation."""
    fd = _median_dem(planar, front)
    if fd is None:
        return None
    pd = _median_dem(planar, pad_airside_frontage(planar, law, pad_id, rel=rel))
    if pd is None:
        pd = pad_area_weighted_dem(planar, pad_poly, pad_rim)
    if pd is None:
        return None
    return fd - pd


def _groundside_geoms(planar: PlanarMap, law: Law
                      ) -> list[tuple[int, str, str, set[int], Polygon]]:
    """``(face id, role, ref, ring vertices, plan polygon)`` per GROUNDSIDE
    PAVEMENT face — the §28 (1) candidate class read from its ONE derivation
    site ``constraints.groundside.groundside_face_roles`` (``parking_lot`` /
    ``groundside_pavement`` / ``service_road`` / ``service_junction``, as
    DATA rather than a literal list here).  Mirrors ``pads._pavement_geoms``
    for the reverse relation."""
    vw = view(planar, law)
    rigid = set(rigid_roles(law))
    out: list[tuple[int, str, str, set[int], Polygon]] = []
    for f in vw.faces_of_role(tuple(r for r in groundside_face_roles(law)
                                    if r not in rigid)):
        ring = vw.rings[f.id]
        vs = {v for cyc in [ring, *vw.holes[f.id]] for v in cyc}
        if not vs or len(ring) < 3:
            continue
        poly = Polygon([vw.xy[v] for v in ring],
                       [[vw.xy[v] for v in h] for h in vw.holes[f.id] if len(h) >= 3])
        if poly.is_empty:
            continue
        if not poly.is_valid:
            poly = poly.buffer(0.0)
            if poly.is_empty or not isinstance(poly, Polygon):
                continue
        out.append((f.id, f.role, f.ref, vs, poly))
    return out


def _airside_pavement_vertices(planar: PlanarMap, law: Law) -> set[int]:
    """Every vertex of an AIRSIDE pavement face — the vertices §28 may never
    make follow a pad.  One vertex has one value (09-01g): a groundside
    face's vertex that is ALSO an apron vertex is the APRON's, and the
    apron's own laws — plus §20, by which the pad already took that apron's
    edge level — are what put it where it is."""
    vw = view(planar, law)
    rigid = set(rigid_roles(law))
    roles = tuple(r for r in pavement_roles(law)
                  if r not in rigid and role_side(law, r) == "airside")
    return {v for f in vw.faces_of_role(roles)
            for cyc in [vw.rings[f.id], *vw.holes[f.id]] for v in cyc}


def groundside_frontage(planar: PlanarMap, law: Law
                        ) -> dict[int, list[tuple[int, str, float, list[int], list[int]]]]:
    """THE §28 RELATION AS DATA — groundside face id -> ``[(pad face id, pad
    ref, contact length in metres, the face's OWN frontage vertices, the
    pad's rim)]``, SENIOR (longest contact) FIRST.

    THE FRONTAGE VERTICES are the face's own ring vertices within
    ``[design] pad_frontage_m`` of the pad's polygon, MINUS the vertices it
    SHARES with the pad (one vertex, one value: a shared vertex already
    stands at the pad's level, joint 0.00 by construction) and MINUS every
    AIRSIDE pavement vertex (:func:`_airside_pavement_vertices`).

    THE CONTACT LENGTH is the length of the face's own ring edges with BOTH
    endpoints on the frontage — §28 (1)'s "largest shared edge", which is
    what decides SENIORITY where a face fronts two pads.

    A PAD THAT FRONTS NOTHING AIRSIDE IS NOT A LEADER HERE (§28 (2)).
    Its own level comes from the groundside face under 10l — that pad
    FOLLOWS the face — so a row the other way would state the same pair
    twice, in opposite directions, and the one-way lag would chase itself.
    ``pads.pad_fronts_airside`` is the single test, read from §20's own
    output so the two directions cannot disagree.

    A groundside face fronting no such pad is absent here and keeps every
    level it has today.

    A FACE WELDED TO THE PAD'S RIM IS NOT A FRONTAGE EITHER (spec §63 (4)
    (iii), owner RULINGS 2026-10-09j): a cell that touches a pad in the
    source geometry shares the rim's vertices (``classify/pad_touch``,
    ``planar/weld``), which are the pad's own columns — the relation is
    stated by identity and no row is minted for the pair.  What remains
    here is the face standing OFF an airside-fronting pad inside the
    radius.

    NOR IS A BUILDING'S LAND SIDE (owner RULINGS 2026-11-10a (5), #1935):
    a lot the pads left beyond any aircraft (``<ref>#beyond<k>``,
    ``planar/reach_after_pads``) stands back from the pad and keeps its own
    ground; the pair is held like a hillside terrace.

    A HILLSIDE TERRACE IS NOT A FRONTAGE (§28 (6), owner RULINGS
    2026-09-13o/13p, the quantity re-based on the pad's AIRSIDE FRONTAGE
    by 2026-09-18c (1)).  A pair whose :func:`pair_dem_step_m` exceeds
    ``[lot] frontage_step_max_m`` is DROPPED here — the face keeps its own
    ground and the step is a lawful terrace.  The owner's reading (13l
    item 1): CYXY's ``building10`` / ``building9`` are cut into a hill
    with the lots arriving at the second storey, and grading those lots to
    the pads made ``dsf:pol129`` a 3.4 m excavation it can never climb out
    of at its 8 % cap.  The count of pairs held is published as
    ``groundside_frontage_level.pairs_held_as_terrace``."""
    # ``pad_fronts_airside`` derives the WHOLE map's relation: read it ONCE,
    # never per pad polygon (#412 R1 — HECA paid 550 whole-map derivations).
    polys = _pad_polys(planar, law)
    fronts = pad_fronts_airside(planar, law) if polys else set()
    pads = [p for p in polys if p[0] in fronts]
    if not pads:
        STATS["groundside_frontage_level"] = {"pairs_held_as_terrace": 0}
        return {}
    vw = view(planar, law)
    r = frontage_radius_m(law)
    tree = STRtree([p[3] for p in pads])
    xy = {v: vx.xy for v, vx in planar.vertices.items()}
    airside = _airside_pavement_vertices(planar, law)
    bound = frontage_step_max_m(law)
    # §20's OWN relation, read ONCE for every pair's pad datum (owner
    # RULINGS 2026-09-18c (1)) — ``pad_frontage`` walks ``_fronting``,
    # which is the expensive half of this module's population.
    front_rel = pad_frontage(planar, law)
    held = 0
    held_pairs: set[tuple[int, int]] = set()
    down: dict[int, list[tuple[int, str, float, list[int], list[int]]]] = {}
    out: dict[int, list[tuple[int, str, float, list[int], list[int]]]] = {}
    for gid, _role, gref, gvs, gpoly in _groundside_geoms(planar, law):
        cand = (tree.query(gpoly, predicate="dwithin", distance=r) if r > 0.0
                else tree.query(gpoly, predicate="intersects"))
        got: list[tuple[int, str, float, list[int], list[int]]] = []
        for pi in cand:
            pid, pref, pgroup, ppoly = pads[int(pi)]
            if gvs & set(pgroup):
                # WELDED AT THE RIM (spec §63 (4) (iii), owner RULINGS
                # 2026-10-09j): a face that shares the pad's rim already
                # stands at the pad's level there — a shared column needs
                # no row, and the face grades away under its own cap
                continue
            front = {v for v in gvs - set(pgroup) - airside
                     if ppoly.distance(Point(*xy[v])) <= r}
            if not front:
                continue
            # §28 (6) A HILLSIDE TERRACE IS NOT A FRONTAGE (owner RULINGS
            # 2026-09-13o, refined 13p).  The bound is PER PAIR and it is
            # read HERE, in the ONE derivation of the relation, so every
            # consumer of `groundside_frontage` (the generator, and any
            # reader of the relation as data) sees the same population —
            # a per-consumer veto is the defect 08-30l names.
            step = pair_dem_step_m(planar, law, front, pid, ppoly, pgroup,
                                   rel=front_rel)
            # THE LAND SIDE STEPS DOWN FROM THE PAD (owner RULINGS
            # 2026-11-10a (5)): a lot the pads left beyond any aircraft
            # (``planar/reach_after_pads``) is held as a terrace, the pad's
            # edge the kerb or wall, whatever the DEM step
            if BEYOND in str(gref) or (step is not None and abs(step) > bound):
                held += 1
                held_pairs.add((gid, pid))
                if not (step is not None and abs(step) > bound):
                    # held only as a land side: it may step DOWN from the
                    # pad and never stand above it (#2279, PHLI: held
                    # free, pav58#apron1#beyond1 read its body's long-wave
                    # trend 2.4-2.6 m over building20's pad on ground
                    # 0.37 m under it)
                    down.setdefault(gid, []).append(
                        (pid, pref, 0.0, sorted(front), list(pgroup)))
                continue
            length = 0.0
            for cyc in [vw.rings[gid], *vw.holes[gid]]:
                for a, b in zip(cyc, cyc[1:] + cyc[:1]):
                    if a in front and b in front:
                        length += exact.hypot(xy[a][0] - xy[b][0],
                                             xy[a][1] - xy[b][1])
            got.append((pid, pref, length, sorted(front), list(pgroup)))
        if got:
            got.sort(key=lambda t: (-t[2], t[0]))
            out[gid] = got
    STATS["groundside_frontage_level"] = {"pairs_held_as_terrace": held}
    per_map(HELD_PAIRS, planar)[_HELD] = held_pairs
    per_map(HELD_PAIRS, planar)[_DOWN] = down
    return out


def held_terrace_pairs(planar: PlanarMap, law: Law) -> set[tuple[int, int]]:
    """THE §28 (6) HILLSIDE TERRACE PAIRS — ``{(groundside face id, pad
    face id)}`` the relation DROPPED because the pair's DEM step exceeds
    ``frontage_step_max_m`` (owner RULINGS 2026-09-13o/13p: "those two
    buildings are cut into the hillside with groundside pavement arriving
    at the second story").  Derived by :func:`groundside_frontage` and
    read here by any OTHER family that must not price the pair as a
    GRADE: issue #264 measured the fallback cap (``pavement_cap``, 29ac)
    welding CYXY ``pav4``'s corner vertex to ``building9``'s pad at 8 %
    over 1.0 m (v2030 -> v4159, 695.01 m) across exactly such a held
    pair, after which the lot climbed at its own 5 % cap 2.88 m over 57 m
    back to its ground — the owner's "dip" beside the terminal.  Dropping
    the fallback family put the lot level at 698.4-698.7 m along the
    whole wall (its DEM, the second storey), the site vertex 695.32 ->
    698.55 m.  ONE derivation: re-run only when this map has none."""
    got = per_map(HELD_PAIRS, planar).get(_HELD)
    if got is None:
        groundside_frontage(planar, law)
        got = per_map(HELD_PAIRS, planar).get(_HELD, set())
    return set(got)


def groundside_frontage_level(planar: PlanarMap, law: Law, airport: Airport
                              ) -> list[Row]:
    """THE GROUNDSIDE FRONTAGE TAKES THE PAD'S EDGE LEVEL (owner RULINGS
    2026-09-11ai-1 -> 2026-09-12r; spec §28 (1)-(2)).  A generator
    (``constraints.GENERATORS``).

    ONE one-way row per FRONTAGE VERTEX of a ``parking_lot`` /
    ``groundside_pavement`` / ``service_road`` / ``service_junction`` face
    that fronts a building pad: that vertex against THE PAD'S OWN VALUE
    THERE — its nearest ``_GS_LEADER_K`` rim vertices, inverse-distance
    weighted, the weights summing to 1 so the row reads in METRES OF
    SURFACE.  The joint is 0.00.

    THE FACE BLENDS INTO ITS OWN BODY and NO BLEND ROW IS MINTED: the
    groundside terrace law is already the face's own within-shape cap
    (``rulesets.<role>.longitudinal`` — 8 % for a service road or an open
    page, 5 % for a lot, ``constraints/roads.road_within_shape``), and a
    second statement of it here would be the census-wrapper defect in
    miniature.  The bank is what that cap leaves once the frontage is held.

    ONE-WAY, THE FACE FOLLOWING (§28 (2), airside is king): ``follows`` is
    the groundside vertex ALONE, so ``solve/design`` strips the pad's
    columns out of the matrix that is factorised and no pad level can move
    at any lag round.

    TWO PADS (§28 (1)): each frontage vertex follows the pad it fronts —
    the NEAREST where it fronts more than one — so a face between two pads
    at different levels grades between them under its own cap; the SENIOR
    pad (the largest contact) carries ``[design] pad_flat`` and a junior one
    the law's own weight, so where the face cannot hold both it holds the
    SENIOR and the junior row's residual IS the reported junior-edge step
    (the ``groundside_frontage`` family's line in ``DesignReport``)."""
    rel = groundside_frontage(planar, law)
    xy = {v: vx.xy for v, vx in planar.vertices.items()}
    rows: list[Row] = []
    for gid, fronted in sorted(rel.items()):
        gface = planar.faces[gid]
        senior = fronted[0][0]
        rim = {pid: pgroup for pid, _pr, _L, _fr, pgroup in fronted}
        ref_of = {pid: pref for pid, pref, _L, _fr, _g in fronted}
        # each frontage vertex follows the pad it fronts; where it fronts
        # more than one, the NEAREST — that is "its own pad's level" (§28 (1))
        claim: dict[int, tuple[float, int]] = {}
        for pid, _pref, _L, front, pgroup in fronted:
            for v in front:
                d = min(exact.hypot(xy[v][0] - xy[u][0], xy[v][1] - xy[u][1])
                        for u in pgroup)
                if v not in claim or d < claim[v][0]:
                    claim[v] = (d, pid)
        by_pad: dict[int, list[int]] = {}
        for v, (_d, pid) in claim.items():
            by_pad.setdefault(pid, []).append(v)
        for pid, vs in sorted(by_pad.items()):
            src = Source(GEN_GS,
                         (GS_LEVEL_RULING if pid == senior
                          else GS_LEVEL_JUNIOR_RULING)
                         + f" ({gface.role}; owner 2026-09-12r 'grade "
                         "frontages only': the face takes the pad's edge "
                         "level along that edge)",
                         (f"face:{gid}", gface.ref, f"pad:{pid}", ref_of[pid]))
            pgroup = rim[pid]
            for v in sorted(vs):
                rows.extend(_two_sided(_edge_terms(v, pgroup, xy), src, (v,)))
    rows.extend(_land_side_rows(planar, xy))
    return rows


def _edge_terms(v: int, pgroup: _t.Sequence[int], xy) -> tuple[tuple[int, float], ...]:
    """``z[v]`` minus THE PAD'S OWN VALUE THERE: its nearest
    ``_GS_LEADER_K`` rim vertices, inverse-distance weighted (§28 (1))."""
    near = sorted((exact.hypot(xy[v][0] - xy[u][0], xy[v][1] - xy[u][1]), u)
                  for u in pgroup)[:_GS_LEADER_K]
    inv = [1.0 / max(1e-3, dd) for dd, _u in near]
    tot = sum(inv)
    terms: dict[int, float] = {v: 1.0}
    for (_dd, u), w in zip(near, inv):
        terms[u] = terms.get(u, 0.0) - w / tot
    return tuple(terms.items())


def _land_side_rows(planar: PlanarMap, xy) -> list[Row]:
    """A LAND SIDE STEPS DOWN FROM ITS PAD, NEVER UP (owner RULINGS
    2026-11-10a (5): "there could be a step there"; #2279).  A lot held
    only because it lies beyond any aircraft keeps its own ground BELOW the
    pad's edge -- one one-sided row per frontage vertex, ``z <= the pad's
    value there``, one-way (the face follows).  Held free, PHLI's
    ``pav58#apron1#beyond1`` read its bending body's long-wave trend and
    stood 2.4-2.6 m over ``building20``'s pad on ground 0.37 m under it."""
    down = per_map(HELD_PAIRS, planar).get(_DOWN) or {}
    rows: list[Row] = []
    for gid, held in sorted(down.items()):
        gface = planar.faces[gid]
        for pid, pref, _L, front, pgroup in held:
            src = Source(GEN_GS, GS_LEVEL_RULING + f" ({gface.role}; owner "
                         "2026-11-10a (5): the land side steps down from the "
                         "pad, never up)", (f"face:{gid}", gface.ref,
                                            f"pad:{pid}", pref))
            for v in front:
                rows.append(Linear(_edge_terms(v, pgroup, xy), None, 0.0, src,
                                   follows=(v,)))
    return rows
