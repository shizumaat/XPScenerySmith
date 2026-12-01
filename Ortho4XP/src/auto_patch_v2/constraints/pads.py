"""BUILDING-PAD generator (RULINGS 2026-09-03h "pads yield", 2026-09-03i
"seniority follows from being governed", 2026-09-01g "weld = value";
``law/structures.toml [building_pad]``, ``precedence.toml`` ``rigid``).

A rigid role's face (a pad) is ONE PLANE whose design target is FLAT
(owner RULINGS 2026-09-09c, verbatim: "building pads are targeting flat,
with up to 1 % allowance where no other solution exists").  Its LEVEL is
still set by what it touches — the shared vertices with the apron carry
the apron's own law, so the pad is levelled by its contact and never a
pin the apron must climb to (03h).  No seat pin exists in v2.

THE PAD IS NO LONGER A HARD ``Flat``.  Until 09c it was a ``Flat`` group,
which ``solve/rows._reduce`` merges into ONE COLUMN: the pad was exactly
flat and every surface welded to it was dragged to that one level, which
is strictly stronger than the owner's law and has no way to express
"where no other solution exists".  It is now:

* :func:`pad_flats` — the FLATNESS TARGET, ``|z_i - z_j| <= 0`` over
  every pair of the pad's rim (a ``Diff`` at cap 0), priced at
  ``[design] pad_flat`` (``pad_flat_rulings`` names this ruling head), a
  weight an order above the law's, so a pad comes out flat wherever the
  geometry allows one;
* :func:`pad_slope_ceiling` — the HARD CEILING, ``|z_i - z_j| <=
  pad_slope_max * d_ij`` over the same pairs, ruling head listed in
  ``[design] hard_rulings`` beside the runway rows and the 5 % pavement
  ceiling.  Over EVERY pair, because "the plane's tilt" is exactly "no
  two points of the pad differ by more than 1 % of their separation";
  over consecutive pairs alone a fan of small steps could add up.

``emit.within_shape.pad_slope_max`` is the ONE derivation site of the
1 % (``verify/pads.py`` reads the same value).

THE PAD IS ONE PLANE FITTED TO ITS FRONTAGE (owner RULINGS
2026-09-10l "Pad takes the apron edge level", refined by 2026-09-10y).
Until 10l a pad had NO level of its own beyond flatness: its plane found
whatever level minimised bending against everything it touched, and at
LEMD's T4S pit corner that dragged apron ``pav16``'s own hole ring 1.1 m
below the apron it belongs to — the apron tiered DOWN into the terminal
(10k: the rim "held by bending alone").  Round 1 answered it by letting
each pad vertex follow the frontage NEAREST IT; that made the pad stop
being one plane (``pad_flat`` rows 5 -> 38) and was REFUTED and deleted
(10y).  Under 10y:

* :func:`pad_flats` — THE PAD IS ONE PLANE, TARGETING FLAT (09c): every
  pair of its rim at cap 0, priced at ``[design] pad_flat``, the vertices
  it SHARES with its frontage included.  That near-rigid plate is what
  makes the rows below a PLANE FIT instead of a per-vertex pull.  Two
  round-2 alternatives were measured and REFUTED: dropping the pairs
  footed on a contact (round 1 — the pad stopped being one plane,
  ``pad_flat`` rows 5 -> 38, 10y), and stating the plane as HARD
  coplanarity identities against three basis vertices — at
  ``hard_weight`` those transmit whatever ELSE a pad's rim touches (LEMD
  T4S: 49 rim vertices on a basin's retaining wall against 11 on the
  apron it fronts) a hundred times harder than a level row can answer,
  and the pad came out 0.34 m BELOW the round-0 surface.
* :func:`pad_frontage_level` — THE FIT (10y): one ONE-WAY row per
  frontage CONTACT, the contact against THE PAVEMENT'S OWN VALUE THERE
  (:func:`pad_frontage_leaders`, read in a band so the pad cannot read a
  level it has itself pulled).  A contact is welded into the plate, so
  many such rows over one pad are the least-squares fit of its plane —
  level, and tilt inside the hard 1 % ceiling — to its frontage.  The
  SENIOR frontage's rows carry ``pad_flat`` and a junior's the law's own
  weight, so where one plane cannot meet both the pad follows the senior
  and the miss is the ``pad_level`` family's reported residual.
* the pad's own DEM DATUM (09p (3)) applies ONLY to a pad that fronts no
  pavement — ``solve/design`` §9b drops the vertices of a FRONTING pad
  (:func:`pad_datum_withdrawn`) from every per-body mean.
"""
from __future__ import annotations

import math
import typing as _t

from shapely.geometry import LineString, Point, Polygon
from shapely.strtree import STRtree

from ..geom import exact
from ..law import Law
from ..law.tables import (design as design_law, is_rigid_role, pavement_roles,
                          role_cap, rolled_on_roles, senior_role)
from ..model.airport import Airport
from ..model.constraints import Diff, Linear, Row, Source
from ..model.islands import courtyard_faces
from ..model.planar import (PlanarMap, is_bank_ref, is_collar_ref, is_late_ref, is_osm_ribbon_ref,
                            platform_ref_of)
from .pad_relief import pad_relief_offsets, pad_slope_feet, pad_slope_offsets
from .precedence import view

__all__ = ["pad_flats", "pad_slope_ceiling", "rigid_roles",
           "frontage_near_miss", "frontage_contacts", "pad_frontage_level",
           "pad_shared", "pad_welded_vertices", "rim_strip_ties", "pad_datum_withdrawn",
           "pad_frontage", "FLAT_RULING",
           "CEILING_RULING", "FLAT_AIRSIDE_LED_RULING",
           "pad_frontage_leaders", "LEVEL_MIN_BAND_M",
           "LEVEL_RULING", "LEVEL_JUNIOR_RULING", "GEN_LEVEL",
           "frontage_leaders", "_two_sided", "frontage_radius_m", "SLOPED_CEILING_RULING",
           "pad_fronts_airside",
           "pad_relief_offsets"]

GEN = "pads"
#: The generator's own statistics (``constraints.generate`` publishes them
#: beside its row count as ``pad_flats.<key>``).
STATS: dict[str, dict[str, int]] = {}
#: The LEVEL rows carry their own generator so ``DesignReport.families``
#: reports their residual as its own line (owner 2026-09-10l: "reports
#: the residual"), never lumped with the flatness target.
GEN_LEVEL = "pad_level"

#: The ruling HEAD ``[design] pad_flat_rulings`` names (everything before
#: the first parenthesis, ``solve.design.ruling_head``).
FLAT_RULING = "structures.building_pad flat"
#: §16g (10) (11) (a) (owner RULINGS 2026-09-15z): the head the pad's own
#: FLATNESS row carries when ONE of its two vertices belongs to an AIRSIDE
#: face.  It is in ``[design] one_way_rulings`` — the airside vertex is the
#: LEADER and never moves for a pad (airside is king, 14ai) — and in
#: ``pad_flat_rulings``, because what it states is the same plate at the
#: same price, only pointed the one lawful way.  ATTRIBUTED at HECA's worst
#: airside mover: ``--why-at`` named exactly one binding row on it, this
#: plate at cap 0 with dual 3.61, over a vertex the apron owns.
FLAT_AIRSIDE_LED_RULING = "structures.building_pad flat airside-led"
#: §16g (10) (8) THE PAD IS DROPPED AT THE RIM (owner RULINGS
#: 2026-09-14aj): the head a pad row carries when ONE of its two vertices
#: belongs to an AIRSIDE face.  It is in ``[design] one_way_rulings`` —
#: the airside vertex is the LEADER and never moves for a pad — and in
#: ``hard_rulings``, because what the row states is the pad's own SLOPE
#: CEILING (``pad_slope_max``, 1 %) reaching down to a pinned edge: a
#: BENT SKIRT, not a step and not a free edge.
AIRSIDE_RULING = "structures.building_pad airside skirt"
#: The ruling HEAD ``[design] hard_rulings`` names for the 1 % tilt ceiling.
CEILING_RULING = "structures.building_pad pad_slope_max ceiling"
#: THE SAME CEILING over a pad on a SLOPED BASE (owner RULINGS 2026-11-19o
#: (1); #2184): the 1 % measured from the object's authored plane
#: (``pad_relief.pad_slope_offsets``).  Its own head because it is NOT in
#: ``[design] conforming_hard_rulings``: "the apron grading into it" is the
#: ruling's own sentence, so stage 1 assembles it over the apron rim the
#: pad shares, as it assembles a held pad's frontage hold — ranked with the
#: pad's own hard law (``hard_conflict_ranks``), so an apron or taxi
#: conflict relaxes it and names it.  MEASURED KASE (``Objects/test.obj``):
#: as ``CEILING_RULING`` stage 1 never saw it and the covered parking's pad
#: came out 0.36 m past its 1 % (the apron's own trend decided its rim).
SLOPED_CEILING_RULING = "structures.building_pad authored base plane ceiling"
#: THE SENIOR CLAUSE (owner 2026-09-10y): the ONE one-way row per fronting
#: pad that puts the plane's level at its SENIOR frontage's edge mean
#: where the plane cannot meet every frontage.  Named by ``[design]
#: pad_flat_rulings`` (the pad's own plane weight), ``one_way_rulings``
#: (the pad follows, never pulls) and ``pad_level_rulings`` (the per-body
#: datum withdrawal, §9b).
LEVEL_RULING = "structures.building_pad frontage_level"
#: THE SAME ROW against a JUNIOR fronting pavement, at the LAW's own
#: weight: where one plane cannot meet both frontages it follows the
#: SENIOR one and the miss here is the reported residual.  Named by
#: ``one_way_rulings`` and ``pad_level_rulings``, NOT by
#: ``pad_flat_rulings``.
LEVEL_JUNIOR_RULING = "structures.building_pad frontage_level junior"

#: The basis triangle must be at least this wide and this tall (metres)
#: for its barycentric coordinates to carry a plane.  A SOLVER
#: CONDITIONING guard, not a law value: a pad whose rim is a collinear
#: sliver has no plane to fit and keeps the pairwise FLAT target instead.
_PLANE_MIN_SPAN_M = 1.0

#: §16g (10) (11) (a): how many vertices of its OWN (not shared with an
#: airside face) a pad must carry before its plate's airside pairs are
#: priced one-way toward the pad.  Three, because a plane has three
#: degrees of freedom: with fewer the led rows have no plane to hold and
#: the pad keeps the two-sided weld that is then its only law.  A
#: conditioning guard like :data:`_PLANE_MIN_SPAN_M`, not a law value.
_PLANE_MIN_OWN = 3

#: A pad with more rim vertices than this is priced over a DECIMATED
#: representative set (every k-th vertex) PLUS every consecutive pair,
#: so the pair count stays O(n): the plane's tilt is already witnessed
#: by a well-spread subset, and a solver constant is not a law value.
_MAX_PAIRWISE = 40


def rigid_roles(law: Law) -> tuple[str, ...]:
    """Every role the register marks rigid (data, never a list here)."""
    return tuple(sorted(r for r in law.tables.precedence.roles
                        if is_rigid_role(law, r)))


#: §16g (10) (8): how many SKIRT rows the pass minted (one-way, at the
#: pad's slope ceiling, against an airside leader) and how many pairs it
#: dropped for having both ends on the airside.  The generator publishes
#: them as ``pads.pad_flats.*``.
AIRSIDE_LED: dict[str, int] = {}


def airside_vertices(planar: PlanarMap, law: Law) -> frozenset[int]:
    """§16g (10) (8): every vertex an AIRSIDE face carries —
    ``law.tables.rolled_on_roles`` (the runway family, the taxi family and
    the apron), so a new pavement role joins with no code change.  ONE
    derivation, read by :func:`_pad_rows`."""
    vw = view(planar, law)
    court = courtyard_faces(planar, law)
    out: set[int] = set()
    for f in vw.faces_of_role(tuple(sorted(rolled_on_roles(law)))):
        if f.id in court:
            continue                    # a courtyard is the pad's (islands)
        for ring in [vw.rings[f.id], *vw.holes[f.id]]:
            out.update(ring)
    return frozenset(out)


def is_lower_level(ref: object) -> bool:
    """A LOWER LEVEL of a held block or its riser (owner RULINGS
    2026-10-19ai, ``planar/low_level``): ``<block>/p<k>``, ``k >= 1``."""
    from ..model.planar import plane_origin_ref
    r = platform_ref_of(str(ref))
    return plane_origin_ref(r) != r


def _pad_groups(planar: PlanarMap, law: Law) -> list[tuple[int, str, list[int]]]:
    """``(face id, ref, rim vertices)`` per rigid face — ONE derivation of
    the pad's vertex set, read by both row generators.  A vertex a
    structure RAMP carries (``model.platform.structure_vertices``: a ramp's
    top cut into the pad) is not a point of the pad's plane — its level is
    the ramp's, and the pad's edge to it is the wall; the wall's own top rim
    (a void face's ring) stays a point of the pad."""
    from ..model.platform import structure_vertices
    vw = view(planar, law)
    out: list[tuple[int, str, list[int]]] = []
    struct = structure_vertices(planar, law)
    for f in vw.faces_of_role(rigid_roles(law)):
        group: list[int] = []
        seen: set[int] = set(struct)
        for ring in [vw.rings[f.id], *vw.holes[f.id]]:
            for v in ring:
                if v not in seen:
                    seen.add(v)
                    group.append(v)
        if len(group) >= 2:
            out.append((f.id, f.ref, group))
    return out


def _pavement_faces(planar: PlanarMap, law: Law) -> list[tuple[str, set[int]]]:
    """``(role, vertices)`` per PAVEMENT face — every value role that is
    not a structure (``law.tables.pavement_roles``) and not rigid, so a
    pad touching only another pad fronts nothing.  ONE derivation, read by
    :func:`pad_frontage` and :func:`pad_shared`."""
    vw = view(planar, law)
    rigid = set(rigid_roles(law))
    court = courtyard_faces(planar, law)
    out: list[tuple[str, set[int]]] = []
    for f in vw.faces_of_role(tuple(r for r in pavement_roles(law) if r not in rigid)):
        if f.id in court or is_late_ref(f.ref):   # a ribbon; a §52 facade cell
            continue                    # its courtyard; a ribbon (#100 (c))
        vs = {v for ring in [vw.rings[f.id], *vw.holes[f.id]] for v in ring}
        if vs:
            out.append((f.role, vs))
    return out


def frontage_radius_m(law: Law) -> float:
    """THE PROXIMITY HORIZON (owner RULINGS 2026-09-10ax (1)): ``[design]
    pad_frontage_m``.  A pad EDGE within this of a pavement EDGE fronts
    it, shared vertex or not.  ONE derivation site; a law value, never a
    literal here."""
    return float(design_law(law).pad_frontage_m)


def _pad_polys(planar: PlanarMap, law: Law) -> list[tuple[int, str, list[int], Polygon]]:
    """``(face id, ref, rim vertices, plan polygon)`` per pad — the pad's
    own outline, for the PROXIMITY read.  A pad whose outer ring is a
    sliver (< 3 vertices) has no polygon and is skipped: it can still
    front by a shared vertex."""
    vw = view(planar, law)
    out: list[tuple[int, str, list[int], Polygon]] = []
    for fid, ref, group in _pad_groups(planar, law):
        ring = vw.rings[fid]
        if len(ring) < 3:
            continue
        poly = Polygon([vw.xy[v] for v in ring],
                       [[vw.xy[v] for v in h] for h in vw.holes[fid] if len(h) >= 3])
        if poly.is_empty:
            continue
        if not poly.is_valid:
            poly = poly.buffer(0.0)
            if poly.is_empty or not isinstance(poly, Polygon):
                continue
        out.append((fid, ref, group, poly))
    return out


def _pavement_geoms(planar: PlanarMap, law: Law
                    ) -> list[tuple[str, set[int], Polygon]]:
    """``(role, vertices, plan polygon)`` per PAVEMENT face — the same
    face set as :func:`_pavement_faces`, carrying the outline the
    PROXIMITY read measures against (owner RULINGS 2026-09-10ax (1))."""
    vw = view(planar, law)
    rigid = set(rigid_roles(law))
    court = courtyard_faces(planar, law)
    out: list[tuple[str, set[int], Polygon]] = []
    for f in vw.faces_of_role(tuple(r for r in pavement_roles(law) if r not in rigid)):
        # a pad never fronts its courtyard — nor a MAPPED-ROAD RIBBON (#100
        # round 8, option (c): the ribbon contributes its own stage-2 rows
        # only; a pad's frontage, hence its level, is the ribbon-free map's
        # — measured HECA: building6 took a ribbon as its only frontage and
        # moved 3.13 m whole-plate, building133 2.45 m)
        if f.id in court or is_late_ref(f.ref):   # a ribbon; a §52 facade cell
            continue
        vs = {v for ring in [vw.rings[f.id], *vw.holes[f.id]] for v in ring}
        ring = vw.rings[f.id]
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
        out.append((f.role, vs, poly))
    return out


def _fronting(planar: PlanarMap, law: Law
              ) -> dict[int, dict[str, tuple[set[int], set[int]]]]:
    """THE ONE DERIVATION OF "WHAT DOES THIS PAD FRONT" (owner RULINGS
    2026-09-10ax (1)): pad face id -> ``{pavement role: (CONTACTS, the
    pavement's OWN vertices along that frontage)}``.

    A pad fronts a pavement face two ways, and the ruling makes them one
    law:

    * BY IDENTITY — it SHARES a rim vertex with it (09-01g, the pre-10ax
      reading).  The contacts are those shared vertices; the pavement's
      own vertices are the face's rest.
    * BY PROXIMITY — its EDGE stands within ``[design] pad_frontage_m``
      of the pavement's edge (:func:`frontage_radius_m`).  LEMD
      ``building4`` (way −10936, 66,257 m², 40.4603701 −3.5756711) stands
      1.60 m from ``pav124`` and shared NOTHING, so before 10ax it had no
      frontage row at all and kept its DEM datum while the apron trend
      lifted the pavement — the pad ended 1.58 m BELOW the apron it faces
      and the building floated over the drop (owner's 1.0.310 read,
      RULINGS 2026-09-10aw).  16 of LEMD's 43 pads are in that class.
      The contacts are then the pad's OWN rim vertices within the radius
      of that pavement face, and every one of the face's vertices is its
      own.

    A pad fronting neither way is absent here and keeps its DEM datum
    (09p (3)), exactly as ruled.

    A GROUNDSIDE FACE IS NEVER A FRONTAGE (owner RULINGS 2026-09-12r,
    spec §28 (2) "a groundside neighbour never pulls a pad — airside is
    king"; 2026-10-09j, spec §63 (5) Rule S: pads are senior to roads and
    lots).  Until §28 a car park or a service road entered here as a
    JUNIOR frontage and PULLED the pad; §28 dropped it wherever something
    airside fronted the pad too, and §63 drops it everywhere: a pad with
    no airside frontage is absent here and keeps its DEM datum, and the
    pavement touching it follows (:mod:`constraints.pad_frontage_gs`,
    the rim weld)."""
    from ..law.tables import role_side
    geoms = _pavement_geoms(planar, law)
    r = frontage_radius_m(law)
    tree = STRtree([g[2] for g in geoms]) if geoms else None
    xy = {v: vx.xy for v, vx in planar.vertices.items()}
    out: dict[int, dict[str, tuple[set[int], set[int]]]] = {}
    for fid, _ref, group, poly in _pad_polys(planar, law):
        pad_vs = set(group)
        by_role: dict[str, tuple[set[int], set[int]]] = {}
        cand = ([] if tree is None else
                (tree.query(poly, predicate="dwithin", distance=r)
                 if r > 0.0 else tree.query(poly, predicate="intersects")))
        for gi in cand:
            role, vs, gpoly = geoms[int(gi)]
            hit = vs & pad_vs
            if not hit and r > 0.0:
                # BY PROXIMITY: the pad's own edge vertices facing it
                hit = {v for v in pad_vs - vs
                       if gpoly.distance(Point(*xy[v])) <= r}
            if not hit:
                continue
            c, own = by_role.setdefault(role, (set(), set()))
            c.update(hit)
            own.update(vs - pad_vs)
        by_role = _airside_only(by_role, law)
        if by_role:
            out[fid] = by_role
    # A pad with no polygon of its own (a sliver rim) still fronts by
    # identity — the pre-10ax read, unchanged.
    have = set(out)
    faces = _pavement_faces(planar, law)
    for fid, _ref, group in _pad_groups(planar, law):
        if fid in have:
            continue
        pad_vs = set(group)
        by_role: dict[str, tuple[set[int], set[int]]] = {}
        for role, vs in faces:
            hit = vs & pad_vs
            if hit:
                c, own = by_role.setdefault(role, (set(), set()))
                c.update(hit)
                own.update(vs - pad_vs)
        by_role = _airside_only(by_role, law)
        if by_role:
            out[fid] = by_role
    return out


def pad_fronts_airside(planar: PlanarMap, law: Law) -> set[int]:
    """The pad face ids whose frontage is AIRSIDE pavement — §28 (2)'s
    test, read from :func:`_fronting`'s own output so the two directions
    of the relation cannot disagree.  A pad NOT here either fronts nothing
    (its DEM datum, 09p (3)) or fronts only a groundside face, in which
    case it ALSO keeps its DEM datum (spec §63 (5) Rule S, 09j)."""
    from ..law.tables import role_side
    return {fid for fid, by_role in _fronting(planar, law).items()
            if any(role_side(law, r) == "airside" for r in by_role)}


def _airside_only(by_role: dict[str, tuple[set[int], set[int]]], law: Law
                  ) -> dict[str, tuple[set[int], set[int]]]:
    """A PAD'S SEAT NEVER COMES FROM GROUNDSIDE PAVEMENT (spec §63 (5)
    Rule S; owner RULINGS 2026-10-09j "apron, taxiway and pads all take
    precedence over roads"): the GROUNDSIDE roles are dropped from every
    pad's frontage.  A pad fronts AIRSIDE (§20) or fronts nothing and
    keeps its §9b DEM datum (09p (3)); the road or lot touching it comes
    to IT, never the pad to the road."""
    from ..law.tables import role_side
    return {r: v for r, v in by_role.items()
            if role_side(law, r) == "airside"}


def pad_shared(planar: PlanarMap, law: Law) -> dict[int, set[int]]:
    """Pad face id -> the vertices it SHARES with the AIRSIDE pavement it
    fronts (identity is the weld, 09-01g).  Those vertices belong to the
    pavement too, so under owner RULINGS 2026-09-10l the pad's own
    flatness target never prices a pair footed on one.

    A vertex shared with GROUNDSIDE pavement is NOT here (spec §63 (4)
    (ii), owner RULINGS 2026-10-09j): the pad is senior to the road or lot
    welded to its rim, so that vertex is a PAD column — the pad's plane
    governs it and the pavement's rows conform."""
    from ..law.tables import role_side
    faces = [vs for role, vs in _pavement_faces(planar, law)
             if role_side(law, role) == "airside"]
    out: dict[int, set[int]] = {}
    for fid, _ref, group in _pad_groups(planar, law):
        pad_vs = set(group)
        sh: set[int] = set()
        for vs in faces:
            sh |= vs & pad_vs
        if sh:
            out[fid] = sh
    return out


def pad_welded_vertices(planar: PlanarMap, law: Law) -> frozenset[int]:
    """THE RIM WELD AS DATA (spec §63 (4) / (6), owner RULINGS
    2026-10-09j): every vertex that is BOTH a pad's and a groundside
    value face's — the columns a road or lot welded to a pad shares with
    it.  They are the PAD's (the pad is senior), so no law of the road
    may name their level a second time (``road_ramp.pad_weld_release``).
    Read from the map's own incidence alone: identity is the weld.  A map
    with no faces (a channel-only probe) has none."""
    from ..law.tables import is_value_role, role_side
    faces = getattr(planar, "faces", None) or {}
    rigid = set(rigid_roles(law))
    if not any(f.role in rigid for f in faces.values()):
        return frozenset()
    kind: dict[int, int] = {}
    for fid, f in faces.items():
        kind[fid] = (1 if f.role in rigid else
                     2 if role_side(law, f.role) == "groundside"
                     and is_value_role(law, f.role) else 0)
    out: set[int] = set()
    for v, vx in planar.vertices.items():
        got = {kind.get(q, 0) for q in vx.incident_faces}
        if 1 in got and 2 in got:
            out.add(v)
    # the rim STRIP is part of the weld: its knife-line vertices too
    return frozenset(out | set(rim_strip_ties(planar, law)))


def rim_strip_ties(planar: PlanarMap, law: Law) -> dict[int, tuple[int, float]]:
    """THE RIM STRIP IS PART OF THE WELD (spec §63 (4) / M1; owner RULINGS
    2026-10-09j "welded to the pad", 2026-10-08c (4) / 09d (1) "no step"):
    knife-line vertex -> ``(its nearest rim vertex, their distance)``.

    A welded cell that also bounds airside keeps the set-back knife's cut
    as a seam (``classify/roles._cut_back_groundside``): the knifed body,
    and a strip one knife wide between it and the pad's rim.  The strip has
    no rim -> knife-line ring edge but its two ends, so no cap crosses it,
    and its outer vertices carried the road's own ramp law: measured (lane
    weldverify, HECA ``building12`` | ``route3``) the road stood 0.3-0.78 m
    above the rim inside 0.95 m.  A step.  So a strip's outer vertices are
    PAD columns in effect: tied to the rim under the pad's own tilt
    ceiling (:func:`pad_slope_ceiling`) and released from the road's ramp
    law with the rim (``road_ramp.pad_weld_release``); the road's cap rows
    run from the knife line outward.

    THE KNIFE LINE, read on the map alone (a face carries no evidence, and
    a strip part may run on past the pad's end): every vertex of a
    groundside value face sharing a pad's rim that stands off the rim and
    within the knife (+ the identity grid) of that pad.  A vertex airside
    pavement owns is never tied (airside is king), nor one a pad owns."""
    from ..law.tables import is_value_role, role_side, snap_margin_m
    faces = getattr(planar, "faces", None) or {}
    rigid = [fid for fid, f in faces.items() if is_rigid_role(law, f.role)]
    if not rigid:
        return {}
    reach = (float(law.tables.structures.building_pad.groundside_cutback_m)
             + snap_margin_m(law)
             + float(law.tables.emit.identity.min_distinct_spacing_m))
    air = airside_vertices(planar, law)
    vw = view(planar, law)
    # EVERY face of a rigid role is the pad here (a cluster's pieces, a
    # platform, its collar and bank): the rim is whatever the strip shares
    # with one, and the nearest rim vertex is the one a metre away
    pad_of: dict[int, set[int]] = {}
    polys: dict[int, Polygon] = {}
    def _all(fid: int) -> list[int]:           # the outer ring AND the holes
        return [int(v) for r_ in (vw.rings.get(fid, ()), *vw.holes.get(fid, ()))
                for v in r_]
    for fid in rigid:
        ring = [int(v) for v in vw.rings.get(fid, ())]
        for v in _all(fid):
            pad_of.setdefault(v, set()).add(fid)
        if len(ring) >= 3:
            poly = Polygon([vw.xy[v] for v in ring])
            polys[fid] = poly if poly.is_valid else poly.buffer(0.0)
    out: dict[int, tuple[int, float]] = {}
    for fid, f in faces.items():
        if (is_rigid_role(law, f.role) or not is_value_role(law, f.role)
                or role_side(law, f.role) != "groundside"
                or is_late_ref(f.ref) or is_osm_ribbon_ref(f.ref)):
            continue
        # a strip that runs round a pad piece carries that rim as a HOLE
        ring = _all(fid)
        rim = [v for v in ring if v in pad_of]
        if not rim or len(rim) == len(ring):
            continue
        # a pad is often several faces (a cluster's pieces, a platform and
        # its collar): the strip is read against every one it touches
        parts = [polys[q] for q in sorted({q for v in rim for q in pad_of[v]})
                 if q in polys and not polys[q].is_empty]
        if not parts:
            continue
        for v in ring:
            if v in pad_of or v in air:
                continue
            if min(p.distance(Point(vw.xy[v])) for p in parts) > reach:
                continue                       # beyond the knife line: the road's own
            r = min(rim, key=lambda q: (exact.dist(vw.xy[q], vw.xy[v]), q))
            d = exact.dist(vw.xy[r], vw.xy[v])
            if d > 0.0 and (v not in out or d < out[v][1]):
                out[v] = (r, d)
    return out


def pad_frontage(planar: PlanarMap, law: Law) -> dict[int, dict[str, list[int]]]:
    """THE PAVEMENT EACH PAD FRONTS (owner RULINGS 2026-09-10l/10y), as
    data: pad face id -> ``{pavement role: the CONTACT vertices it shares
    with that role}``.

    A pad FRONTS a pavement face when it SHARES a rim (or hole-rim) vertex
    with it — identity is the weld (09-01g) — and the face's role is a
    PAVEMENT role: ``law.tables.pavement_roles`` (every value role that is
    not a structure) minus the rigid roles, so a pad touching only another
    pad fronts nothing.  The near-miss case, where a sub-metre source
    offset leaves a sliver instead of a shared vertex, is
    :func:`frontage_near_miss`'s and is unchanged.

    THE VERTICES RETURNED ARE THE CONTACTS THEMSELVES — one vertex with
    one value, a pad vertex AND a pavement vertex.  They are what the
    pad's plane is fitted to (10y), and what the pavement's own laws put
    where they are.  Round 1's leaders — the pavement's own vertices one
    ring in — were REFUTED and deleted: they carry the pavement's local
    slope inward, and following them per pad vertex overshot the frontage
    by 0.4 m at LEMD T4S and stopped the pad being one plane.

    A pad that fronts no pavement never appears here and keeps its own DEM
    datum (09p (3))."""
    return {fid: {role: sorted(c) for role, (c, _own) in by_role.items()}
            for fid, by_role in _fronting(planar, law).items()}


def pad_datum_withdrawn(planar: PlanarMap, law: Law) -> set[int]:
    """THE VERTICES OF EVERY FRONTING PAD (owner RULINGS 2026-09-10l):
    ``solve/design`` §9b drops them from every per-body DEM datum mean —
    a fronting pad's level is its frontage's, not the building's terrain.
    The SHARED vertices are NOT withdrawn: they are the pavement's own
    edge (09-01g) and belong in the pavement body's mean.  A PROXIMITY
    contact (owner RULINGS 2026-09-10ax (1)) is a pad vertex and nothing
    else, so it IS withdrawn — the pad's whole plane follows.  A pad that
    fronts nothing is not here and keeps its datum, exactly as ruled."""
    front = pad_frontage(planar, law)
    shared = pad_shared(planar, law)
    out: set[int] = set()
    for fid, _ref, group in _pad_groups(planar, law):
        if not front.get(fid) or is_lower_level(_ref):
            continue
        sh = shared.get(fid, set())
        out.update(v for v in group if v not in sh)
    # owner RULINGS 2026-10-03e (#290): a viaduct's ramp LANDING is held
    # at its deck's level, never at the building's terrain
    # A LOWER LEVEL (RULINGS 2026-10-19ai, ``planar/low_level``) is NOT
    # withdrawn: it stands on its own ground, banded to its block
    from .platform import landing_vertices
    lands = planar.registries.landings
    for ref, vs in landing_vertices(planar).items():
        if lands.get(ref, {}).get("kind") != "low_level":
            out.update(vs)
    return out


def _pairs(group: list[int]) -> list[tuple[int, int]]:
    """The pairs a pad's plane is priced over (module docstring): every
    pair while the rim is small, else every consecutive pair plus every
    pair of a decimated representative set."""
    n = len(group)
    if n <= _MAX_PAIRWISE:
        return [(group[i], group[j]) for i in range(n) for j in range(i + 1, n)]
    step = (n + _MAX_PAIRWISE - 1) // _MAX_PAIRWISE
    reps = group[::step]
    pairs = {(min(a, b), max(a, b))
             for i, a in enumerate(reps) for b in reps[i + 1:]}
    pairs.update((min(group[i], group[i + 1]), max(group[i], group[i + 1]))
                 for i in range(n - 1))
    pairs.add((min(group[-1], group[0]), max(group[-1], group[0])))
    return sorted(pairs)


def _pad_rows(planar: PlanarMap, law: Law, cap: float, ruling: str,
              airport: Airport | None = None, relief: bool = True,
              airside_led: bool = False) -> list[Row]:
    """One ``Diff`` at ``cap`` over every priced pair of every pad — the
    hard 1 % tilt ceiling's row set (09c).  Over EVERY pair, the contacts
    included: "the plane's tilt" is exactly "no two points of the pad
    differ by more than 1 % of their separation", and a contact is a point
    of the pad.

    THE RELIEF TARGET (owner RULINGS 2026-09-11j; spec §11a (2)): where a
    pad stands under a BODY whose ground-contact feet are authored at
    different ``y``, each vertex carries an OFFSET above the pad's level
    (``pad_relief.pad_relief_offsets``, the one derivation) and the row is
    priced on the LEVEL plane — ``rel = offset[a] - offset[b]``.  A
    flat-footed body has every offset 0 and the rows are exactly today's.

    ONLY THE TARGET CARRIES THE RELIEF (owner RULINGS 2026-09-12u, spec
    §30 (1); ``relief=False``).  Until 12u the hard 1 % CEILING read the
    offsets too, and that made the authored relief a DEMAND on the
    surface: at LEMD T4S an apron rim vertex inheriting a foot's −2.20 m
    put a 2.20 m step over 3.0 m of apron into the active set against the
    5 % pavement ceiling's 0.15 m — a mutually infeasible pair no surface
    satisfies, which shipped as 725 violated hard rows (365 pad ceiling /
    357 pavement ceiling) and a worst residual of 1.3037 m.  The ceiling
    says exactly what its own docstring says — "no two points of the pad
    differ by more than 1 % of their separation" — and the relief stays
    expressed by the ``pad_flat`` TARGET (weight 3,000, ten times
    ``law``), which is where a target belongs."""
    xy = {v: vx.xy for v, vx in planar.vertices.items()}
    # 19o (1): a SLOPED base's plane is one plane — the ceiling reads it
    # too ("the 09c 1 % allowance measured from it"); the per-foot relief
    # stays the target's alone (12u)
    plane = pad_slope_offsets(planar, law, airport) if airport is not None else {}
    off = (pad_relief_offsets(planar, law, airport) if relief else plane) \
        if airport is not None else {}
    rows: list[Row] = []
    # §30 (4): a TERMINAL CLUSTER's faces are ONE plane — one plate, one
    # ceiling.  Every other pad is its own entry, exactly as before.
    from .cluster_pad import cluster_pairs, plane_groups
    # §16g (8) AS NARROWED BY (10) (owner RULINGS 2026-09-14x): 14u's
    # derived pads WITHIN a cluster are withdrawn and mint no row here.
    # A touching body at a different authored floor is now a different
    # CLUSTER with its own pad at its own level (``plan_clusters``'s
    # floor split), so there is no cluster spanning pads to derive
    # across; the step between two touching clusters' pads is the ground
    # law's declared terrace joint (§23) and is PUBLISHED, not priced
    # (``cluster_pad.cluster_offsets`` / ``TOUCHING_STEPS``, read by
    # ``pipeline/publication``).  ``off`` therefore carries §30 (6)'s
    # per-vertex relief alone, as it did before 14u.
    # §30 (4) (RULINGS 2026-09-13cc/13ce): a CLUSTER's plane is priced
    # per-face-complete PLUS cross-links, never over the concatenated rim
    # — the merged reading was measured inert (see ``cluster_pairs``).
    AIRSIDE_LED.clear()
    # unit-platform spec §3 P1/P2: a COLLAR face rides its platform's plane
    # group for the frontage it carries, never for the plate — its
    # vertices are priced by ``constraints.platform`` alone
    per_face = {q: g for q, r_, g in _pad_groups(planar, law)
                if not is_bank_ref(r_)}
    n_cross = 0
    # §16g (10) (11) (a) THE PAD'S PLATE IS ONE-WAY TOWARD THE PAD (owner
    # RULINGS 2026-09-15z; lane ``v2padqp`` r2).  ATTRIBUTED FIRST, at the
    # row: `--why-at` on HECA's worst airside mover between the pads-OFF
    # and pads-ON arms (+3.610 m at 30.11038632205,31.39574702991, roles
    # ``apron``+``building``) names ONE binding row — ``pads cap 0.00 % x
    # 8.7 m`` with dual 3.61 — i.e. THIS plate, two-sided over a vertex
    # the APRON owns.  A shared vertex is one unknown (09-01g), so the
    # plate's target and the apron's own target are peers there and the
    # plate (weight ``pad_flat``, ten times ``law``) wins: the apron rises
    # to the pad.  That is the defect §16g (10) (5) forbids and 14ai's
    # "the airside is the datum, the pad never pulls it" names.
    #
    # So a pair with ONE end on airside is priced ONE-WAY with the PAD's
    # own vertex as the follower: the airside column leaves the matrix for
    # the right-hand side at its own value, the pad's vertex chases it.
    # A pair with BOTH ends on airside is DROPPED — the pad has no
    # business pricing a pair the airside already owns (r5 measured that
    # withdrawal worth 4,008 pairs on its own scope).  The pad's INTERIOR
    # pairs stay two-sided at cap 0, which is 14al's rigid core and the
    # form that did not collapse; r4/r5 refuted a WHOLE-plate one-way, not
    # this one, and their remaining objection — a lagged row has nothing
    # holding the pad inside a round — was measured under the
    # non-converging fixed point that §20c has since replaced.
    air = airside_vertices(planar, law) if airside_led else frozenset()
    n_led = n_dropped = n_in_pavement = 0
    # §16g (10) (8) IS WITHDRAWN — NO SKIRT (owner RULINGS 2026-09-14ay,
    # confirmed 14bn; lane ``v2padjoin`` round 3).  A pad touching an
    # apron takes the apron's level along the shared edge and stays ONE
    # PLANE within its 1 % ceiling, full stop: the vertices it shares
    # with airside are vertices of the plate like any other (09-01g,
    # contact = value), priced two-sided at the cap this call was asked
    # for.  The whole band machinery — the rigid core, the one-way and
    # then two-sided skirt row at a relaxed ceiling, the both-ends-
    # airside withdrawal, ``[placement] pad_skirt_m`` and ``[within_
    # shape] pad_skirt_max_slope`` — is DELETED with it.
    #
    # WHY, MEASURED (this lane, rounds 2-3).  The skirt existed because a
    # rigid plane cannot meet a CURVED apron edge (14ay): the difference
    # had to go somewhere, and 14al/14au put it in a 5 % skirt band.
    # 14ay's answer is that the APRON must be planar where it meets the
    # pad — §30 (4)'s collar — and with a collar there is nothing for a
    # skirt to absorb.  Round 2 measured the cost of keeping both: with
    # the collar armed at HECA the worst stage-2 rows were the skirt's
    # own (``building_pad airside skirt`` 7.07 -> 8.58 m) and they
    # carried most of the certificate's 151 -> 1,318 infeasible rows.
    led_ruling = (FLAT_AIRSIDE_LED_RULING + ruling[len(FLAT_RULING):]
                  if ruling.startswith(FLAT_RULING) else ruling)
    from .platform import contact_led_refs, flat_held_refs
    led_refs = contact_led_refs(planar, law) if cap <= 0.0 else frozenset()
    flat_refs = flat_held_refs(planar, law)
    for fid, ref, group, fids in plane_groups(planar, law, airport):
        src = Source(GEN, ruling, (f"face:{fid}", ref))
        src_led = Source(GEN, led_ruling, (f"face:{fid}", ref))
        sloped_src = (Source(GEN, SLOPED_CEILING_RULING + ruling[len(CEILING_RULING):],
                             (f"face:{fid}", ref))
                      if not relief and ruling.startswith(CEILING_RULING) else None)
        plate_fids = [q for q in fids if q in per_face]
        # unit-platform spec §1 (1): a PLATFORM is ONE plane (its hard
        # ``platform plane`` rows carry no relief, RULINGS 12u) — the
        # plate over it prices no §30 (6) per-vertex relief either, or the
        # two contest the plane (measured HECA T3: 0.56 m residual)
        # (spec §56 (3): a unit pad FLAT at its datum is that plane — there
        # is no collar; a landing keeps its ``#collar``)
        platformed = any(is_collar_ref(planar.faces[q].ref)
                         or str(planar.faces[q].ref) in flat_refs for q in fids)
        # SPEC-AUTHOR RULINGS 2026-09-29s (A) (#96): a platform's TILT is
        # FREE within the 1 % ceiling — its plane is contact-led
        # (``platform.platform_level_rows``) and held one plane by the hard
        # ``platform plane`` rows, so the cap-0 zero-tilt target no longer
        # prices it (measured: it pinned HECA ``building4`` flat over a
        # frontage rising 7 m).  The hard 1 % CEILING (``cap`` > 0) stays.
        # (E) the same for a REFUSED platform's plate that fronts airside
        # (``platform.refused_plates``: contact-led, one hard plane over its
        # own vertices) — only where the group is that plate alone.  A
        # platform with no welded contact keeps its target (nothing leads it)
        if cap <= 0.0 and led_refs and {
                platform_ref_of(str(planar.faces[q].ref)) for q in fids} <= led_refs:
            continue
        if len(plate_fids) > 1:
            prs, k = cluster_pairs(planar, [per_face[q] for q in plate_fids],
                                   own=(None if not air else
                                        {v for v in group if v not in air}))
            n_cross += k
        else:
            prs = _pairs(group)
        # THE PAD WHOLLY INSIDE PAVEMENT KEEPS ITS TWO-SIDED PLATE (r5's
        # own clause, measured: 30 such pads at HECA — the OSM
        # pad-in-an-apron class).  Every one of its vertices is airside, so
        # the rule below would leave it no plate at all and it would be
        # r3's collapse.  It has no airside to yield to that is not itself.
        own = [v for v in group if v not in air] if air else group
        # A PLANE NEEDS THREE POINTS OF ITS OWN.  The pad keeps its
        # two-sided plate where it has fewer — the OSM pad-in-an-apron
        # class (r5's 30 HECA pads) and its near neighbour, the pad whose
        # rim is all weld but for a corner: with one or two own columns
        # there is no plane for the led rows to hold, and withdrawing the
        # two-sided pairs leaves the pad with no law at all (r3's
        # collapse; MEASURED on the §30 (4) twin's 8-vertex pads, 1 own
        # each: the cluster's two plates came apart 0.86 m).  A SOLVER-
        # CONDITIONING guard of the same kind as ``_PLANE_MIN_SPAN_M``,
        # not a law value.
        led_here = bool(air) and len(own) >= _PLANE_MIN_OWN
        if air and not led_here:
            n_in_pavement += 1
        for a, b in prs:
            if a == b:
                continue
            d = exact.hypot(xy[a][0] - xy[b][0], xy[a][1] - xy[b][1])
            if d <= 0.0:
                continue
            follows = None
            # 19o (1) "the apron grading into it": a SLOPED pad's plate
            # LEADS its rim — two-sided, the pairs the airside owns kept —
            # so the apron's own level wins (a ``Diff`` prices differences
            # only) and its tilt is drawn to the authored plane
            if led_here and not (a in plane and b in plane):
                aa, bb = a in air, b in air
                if aa and bb:
                    n_dropped += 1       # the airside owns both ends
                    continue
                if aa or bb:
                    follows = (b,) if aa else (a,)
                    n_led += 1
            if sloped_src is not None and a in off and b in off:
                rows.append(Diff(a, b, cap, d, sloped_src,
                                 rel=off[a] - off[b], follows=follows))
                continue
            rows.append(Diff(a, b, cap, d,
                             src_led if follows is not None else src,
                             rel=(0.0 if platformed
                                  else off.get(a, 0.0) - off.get(b, 0.0)),
                             follows=follows))

    if airside_led:
        AIRSIDE_LED["airside_led_rows"] = n_led
        AIRSIDE_LED["both_airside_dropped"] = n_dropped
        AIRSIDE_LED["pads_without_own_plane"] = n_in_pavement
    STATS.setdefault("pad_flats", {})["cluster_cross_links"] = n_cross
    STATS.setdefault("pad_flats", {}).update(AIRSIDE_LED)
    return rows


def pad_flats(planar: PlanarMap, law: Law, airport: Airport) -> list[Row]:
    """THE PAD IS ONE PLANE, TARGETING FLAT (owner RULINGS 2026-09-09c;
    10y "09c stands"): every pair of the pad's rim at cap 0, priced at
    ``[design] pad_flat`` — over the WHOLE rim, the vertices it shares
    with the pavement it fronts included.

    Over every pair this is what MAKES the pad one plane: a cap-0 row per
    pair at a weight an order above the law's is a near-rigid plate, and
    the plate is what carries a per-contact level row (:func:`pad_frontage_
    level`) into a LEVEL AND A TILT for the whole pad instead of a dent at
    one vertex.  Round 1 dropped the pairs footed on a contact and the pad
    stopped being one plane (``pad_flat`` rows 5 -> 38, RULINGS 10y);
    round 2 tried the coplanarity identity as HARD rows instead and that
    was REFUTED too — at ``hard_weight`` the identity transmits whatever
    a pad's OTHER neighbour pulls with (LEMD T4S: 49 rim vertices on a
    basin's retaining wall against 11 on the apron it fronts) a hundred
    times harder than any level row can answer, and the pad came out
    0.34 m BELOW the round-0 surface.  The plate is soft on purpose."""
    return _pad_rows(planar, law, 0.0, FLAT_RULING + " (2026-09-09c; "
                     "09-01g weld = value; 03h pads yield)", airport,
                     airside_led=True)


#: THE FRONTAGE IS READ IN A BAND (owner RULINGS 2026-09-10y, measured by
#: this lane): the pavement's value at a contact cannot be read from the
#: pavement's nearest own vertex — that vertex is a metre from the pad and
#: the pad has already pulled it there (MEASURED: with the nearest own
#: vertex as the leader the LEMD T4S rows read a level the pad itself had
#: lowered and lifted nothing).  It is read from the pavement's own
#: vertices between these plan distances of the contact — far enough out
#: that the pavement stands at its own level, near enough to be the same
#: edge.  Solver constants, not law values; the one-way LAG is what makes
#: the read exact, since the pavement's grade INTO the pad — the whole
#: defect 10l names — falls to zero as the pad rises to meet it.
_LEADER_MIN_M = 10.0
#: The twins read the band's inner edge by name.
LEVEL_MIN_BAND_M = _LEADER_MIN_M
_LEADER_MAX_M = 50.0
#: At most this many own vertices carry one contact: an index constant.
_LEADER_K = 8
#: THE LEADER MUST STAND ON THE FRONTAGE (lane ``v2green2``, RULINGS
#: 2026-09-10bb round; the defect the ground datum of 10av exposed).  The
#: radial band above answers "how far from the contact", and says nothing
#: about WHICH WAY.  Since 10av every adjacent-ground vertex carries a
#: weak DEM datum, so a pavement face now TILTS ACROSS ITS WIDTH between
#: its two ground edges — and for an apron 40 m wide the 10..50 m band of
#: a contact at its middle contains ONLY the FAR EDGE, 40 m away and at
#: the OTHER ground's level.  MEASURED, the two-pavement twin: the apron
#: stood at 700.44 m where the pad fronts it and the band read it at
#: 699.32 m, 1.1 m below, and pulled the pad 0.16 m UNDER the lower of
#: its two frontages — under 10l/10k-1 (A) the pad takes the pavement's
#: EDGE level, which is the one level the far band cannot see.
#:
#: So a leader is first sought among the pavement's own vertices that
#: stand ON the frontage: its NEAREST RING to the pad — every own vertex
#: whose plan distance to the pad is within this of the nearest own
#: vertex's — taken nearest-first and still no nearer than
#: ``_LEADER_MIN_M`` to the contact (10y arm B's protection is the MIN,
#: and it is kept).  A ring measured from the pad's own nearest own
#: vertex SCALES: it is the hole ring for a pad cut out of an apron
#: (2 m), the facing kerb for a pad fronting by proximity (a few m), the
#: edge continuation past the pad's corners for the twin's 120 m pad
#: against a 40 m apron (11 m) — and in every case it excludes the face's
#: FAR edge, which is at least the face's own width away.  The radial
#: band is the fallback where a face has no such ring (it is all edge:
#: the 10y case, unchanged).
_LEADER_NEAR_M = _LEADER_MIN_M


def pad_frontage_leaders(planar: PlanarMap, law: Law
                         ) -> dict[int, dict[str, list[tuple[int, list[tuple[int, float]]]]]]:
    """THE FIT'S ROWS AS DATA (owner RULINGS 2026-09-10y): pad face id ->
    ``{pavement role: [(contact vertex, [(leader vertex, weight), ...])]}``
    — THE PAVEMENT'S OWN VALUE AT EACH CONTACT, read in the band
    ``_LEADER_MIN_M .. _LEADER_MAX_M`` and inverse-distance weighted (the
    weights sum to 1, so the row is stated in metres of surface).

    Never the CONTACT itself, which is a pad vertex too — the plane passes
    through it, so a row against it says only that the plane equals itself
    (MEASURED, round 2 arm A: the LEMD T4S pad sank 0.9 m with its
    frontage and its basin wall pulling it equally).  Never the nearest
    own vertex either (arm B, above).  A pavement face with no own vertex
    in the band falls back to its nearest ``_LEADER_K`` — a face smaller
    than the band is all edge, and its own level is the only one it has."""
    polys = {fid: poly for fid, _ref, _g, poly in _pad_polys(planar, law)}
    out: dict[int, dict[str, list[tuple[int, list[tuple[int, float]]]]]] = {}
    for fid, by_role in _fronting(planar, law).items():
        poly = polys.get(fid)
        got: dict[str, list[tuple[int, list[tuple[int, float]]]]] = {}
        for role, (contacts, own) in by_role.items():
            near = None
            if poly is not None and own:
                dist = {v: poly.distance(Point(*planar.vertices[v].xy))
                        for v in own}
                cut = min(dist.values()) + _LEADER_NEAR_M
                near = {v for v, dd in dist.items() if dd <= cut}
            per = frontage_leaders(planar, contacts, own, near=near)
            if per:
                got[role] = per
        if got:
            out[fid] = got
    return out


def frontage_leaders(planar: PlanarMap, contacts: _t.Iterable[int],
                     own: _t.Iterable[int],
                     near: _t.Optional[_t.Set[int]] = None
                     ) -> list[tuple[int, list[tuple[int, float]]]]:
    """THE PAVEMENT'S OWN VALUE BESIDE EACH CONTACT — ``[(contact vertex,
    [(leader vertex, weight), ...])]``, the leaders read from ``own`` in
    the band ``_LEADER_MIN_M .. _LEADER_MAX_M`` of the contact and
    inverse-distance weighted (the weights sum to 1, so a row stated over
    them reads in METRES OF SURFACE).

    ONE derivation site (owner ruling 7e90032, extend a near-fit): the pad
    frontage level (10l/10y) and the STRUCTURE RIM's flush contact
    (2026-09-10an, ``constraints.structures.rim_level``) ask the same
    question — where does the pavement stand beside this vertex — and a
    second implementation of the band would be the census-wrapper defect
    in miniature.  ``own`` with no member in the band falls back to its
    nearest ``_LEADER_K``: a face smaller than the band is all edge, and
    its own level is the only one it has.

    ``near`` — the subset of ``own`` that STANDS ON THE FRONTAGE (see
    ``_LEADER_NEAR_M``) — is preferred wherever the caller can name it:
    its members ≥ ``_LEADER_MIN_M`` from the contact, NEAREST FIRST and
    with no outer bound, because along a frontage the pavement holds one
    level for a long way while ACROSS it 40 m already reaches the other
    ground.  The radial band is what remains where ``near`` is unknown or
    empty."""
    own_l = sorted(own)
    if not own_l:
        return []
    near_l = sorted(near) if near else []
    xy = {v: planar.vertices[v].xy for v in {*own_l, *contacts}}
    per: list[tuple[int, list[tuple[int, float]]]] = []
    for c in sorted(contacts):
        qx, qy = xy[c]
        band: list[tuple[float, int]] = []
        if near_l:
            dn = sorted(((exact.hypot(xy[v][0] - qx, xy[v][1] - qy), v)
                         for v in near_l))
            band = [(dd, v) for dd, v in dn if dd >= _LEADER_MIN_M][:_LEADER_K]
        d = sorted(((exact.hypot(xy[v][0] - qx, xy[v][1] - qy), v) for v in own_l))
        if not band:
            band = [(dd, v) for dd, v in d
                    if _LEADER_MIN_M <= dd <= _LEADER_MAX_M][:_LEADER_K]
        if not band:
            band = d[:_LEADER_K]
        inv = [1.0 / max(1e-3, dd) for dd, _v in band]
        tot = sum(inv)
        per.append((c, [(v, w / tot) for (_dd, v), w in zip(band, inv)]))
    return per


def pad_frontage_level(planar: PlanarMap, law: Law, airport: Airport
                       ) -> list[Row]:
    """THE PLANE IS FITTED TO ITS FRONTAGE (owner RULINGS 2026-09-10l,
    10k-1 = (A) "Pad takes the apron edge level"; the fit is 10y's).

    ONE row per fronting pad and role: the pad's OWN MEAN — every rim
    vertex at weight ``1/n``, so the row moves the pad's LEVEL and warps
    nothing — against THE PAVEMENT'S OWN VALUE AT ITS CONTACTS
    (:func:`pad_frontage_leaders`, the mean over the contacts of the
    pavement's own level in a band beside each).  ONE-WAY with the pad as
    the follower: the pad follows the pavement and never pulls it.

    A LEVEL ROW, NOT A PER-VERTEX PULL.  Round 1 minted one row per pad
    VERTEX and the pad stopped being one plane (10y).  Round 2 tried one
    per CONTACT — welded into the plate (:func:`pad_flats`) they are the
    least-squares fit of the plane in principle, but the plate is finite
    and they warp it: MEASURED at LEMD, the worst pad's residual from its
    own least-squares plane went 0.077 -> 0.569 m and the ``pad_flat``
    verify rows 6 -> 11.  A row on the pad's own mean cannot warp it at
    all, and the pad's LEVEL is what 10l is about.

    SENIORITY (10y): the SENIOR frontage's row (``precedence.toml``:
    runway family > taxi > apron > road) is priced at ``[design]
    pad_flat`` and a junior frontage's at the law's own weight, so a pad
    between two frontages follows the senior and the miss against the
    junior is the reported residual of the ``pad_level`` family.

    A pad that fronts no pavement mints nothing here and keeps its own DEM
    datum (09p (3))."""
    lead = pad_frontage_leaders(planar, law)
    shared = pad_shared(planar, law)
    rows: list[Row] = []
    # §30 (4): a CLUSTER is ONE plane, so it takes ONE level fit — its
    # whole rim against the leaders of EVERY face's frontage, seniority
    # read over the union.  The frontage relation itself is per face and
    # untouched (the consumer census): a cluster fronts what its faces
    # front.
    from .cluster_pad import plane_groups
    from ..model.platform import datum_vertices
    held = datum_vertices(planar, law)
    for fid, ref, group, fids in plane_groups(planar, law, airport):
        if is_lower_level(ref):
            # a LOWER LEVEL (owner RULINGS 2026-10-19ai) fronts nothing at
            # the airside's level: its block does, and it stands a storey
            # down, banded to that block (``platform.landing_rows``) —
            # MEASURED KATL: facing the apron across its riser, its mean was
            # held toward the apron and it rose to the band's top
            continue
        if held and platform_ref_of(str(ref)) in held:
            # flat-pad spec §3 C6 (RULINGS 2026-09-30f/r): a HELD block's
            # level IS its frontage hold (``platform.frontage_hold_rows``)
            continue
        by_role: dict[str, list[tuple[int, list[tuple[int, float]]]]] = {}
        for q in fids:
            for role, pairs in (lead.get(q) or {}).items():
                by_role.setdefault(role, []).extend(pairs)
        if not by_role:
            continue                       # fronts nothing: its DEM datum
        sh: set[int] = set()
        for q in fids:
            sh |= shared.get(q, set())
        top = senior_role(law, sorted(by_role))
        # §9b reads the FOLLOWERS: a fronting pad's own vertices carry no
        # DEM datum (10l).  Its CONTACTS are the pavement's edge and stay
        # in the pavement body's mean.
        own = tuple(sorted(set(group) - sh))
        if not own:
            continue        # every rim vertex IS the pavement's: nothing follows
        for role, pairs in by_role.items():
            terms: dict[int, float] = {v: 1.0 / len(group) for v in group}
            for _c, lw in pairs:
                for j, wj in lw:
                    terms[j] = terms.get(j, 0.0) - wj / len(pairs)
            src = Source(GEN_LEVEL,
                         (LEVEL_RULING if role == top else LEVEL_JUNIOR_RULING)
                         + f" ({role}; owner 2026-09-10l 10k-1 = A; "
                         "10y the plane's level from its frontage)",
                         (f"face:{fid}", ref, f"pavement:{role}"))
            # THE ROW IS ONE-WAY IN CONSTRUCTION (owner RULINGS
            # 2026-09-10ax (1), answering 10at): the followers are the
            # PAD'S OWN PLANE — its non-shared vertices.  A vertex the pad
            # SHARES with the pavement is a PAVEMENT vertex (09-01g: one
            # vertex, one value) and enters as a LEADER, on the right-hand
            # side at its previous outer-round value (§9b).  Until 10ax
            # the follower set was the whole rim, contacts included, so a
            # pad's own mean reached back into the shared vertices and
            # MOVED the pavement: `why` read `pad_frontage_level` +1.30 m
            # on LEMD's T4S apron corner (10at).  The row now moves the
            # pad up OR down to the pavement and the pavement never feels
            # it — proved against a no-pad-row arm.
            rows.extend(_two_sided(tuple(terms.items()), src, own))
    return rows


def _two_sided(terms: tuple[tuple[int, float], ...], src: Source,
               follows: tuple[int, ...]) -> list[Row]:
    """An EQUALITY as the solve's own vocabulary: two one-sided ``Linear``
    targets at 0 (``solve/rows._law_sides`` reads a ``lo == hi`` row as a
    two-sided equality priced at the LAW's weight, which is not what a pad
    row is priced at)."""
    return [Linear(terms, None, 0.0, src, follows=follows),
            Linear(tuple((v, -c) for v, c in terms), None, 0.0, src,
                   follows=follows)]


def _sloped_plane_rows(planar: PlanarMap, law: Law, airport: Airport | None) -> list[Row]:
    """A pad on a SLOPED BASE IS ONE PLANE, HARD (owner RULINGS 2026-11-19o
    (1) with 09c "one plane"): every vertex of the ref on the plane through
    three basis vertices (``platform.coplanar_rows``, head ``platform
    plane`` — hard, the pad's tier, assembled by stage 1 like the sloped
    ceiling).  MEASURED KASE: with the plate's soft pairs alone the covered
    parking's 230 m strip pad bent 0.10 m off one plane between the apron
    rows that share its whole rim; the flat held pad it replaces was exact."""
    from .platform import PLANE_RULING, coplanar_rows
    plane = pad_slope_offsets(planar, law, airport) if airport is not None else {}
    if not plane:
        return []
    by_ref: dict[str, list[int]] = {}
    for _fid, ref, group in _pad_groups(planar, law):
        if group and all(v in plane for v in group):
            have = by_ref.setdefault(str(ref), [])
            have.extend(v for v in group if v not in have)
    feet = pad_slope_feet(planar, law, airport)
    air = airside_vertices(planar, law) if feet else frozenset()
    xy = {v: vx.xy for v, vx in planar.vertices.items()}
    rows: list[Row] = []
    for ref, vs in sorted(by_ref.items()):
        src = Source(GEN, PLANE_RULING + " (owner RULINGS 2026-11-19o (1): a pad on a "
                     "sloped base is one plane)", (ref, "sloped"))
        rows.extend(coplanar_rows(xy, vs, src) or ())
        if ref in feet:
            rim = [v for v in vs if v in air]
            rows.extend(_feet_rows(xy, vs, rim, feet[ref], Source(
                GEN, PLANE_RULING + " (#2274: a fixed-on-ground body's feet)", (ref, "feet")),
                float(law.tables.emit.design.hard_tol_m)))
    return rows


def _feet_rows(xy: dict, vs: list[int], rim: list[int], field, src: Source,
               tol: float) -> list[Row]:
    """A FIXED-ON-GROUND BODY'S FEET (#2274, ``geom/seat_plane``): X-Plane
    stands the body rigid on the ground at one point, so the pad's one
    plane, read at each foot over the plane at that point, stays between
    the foot's ``low`` and ``high``.  Read off the pad's airside ``rim``
    where that spans a plane: stage 1 solves it, and stage 2 only continues
    its plane.  ``tol`` (the bar a hard row settles at)
    comes off both, so the settled plane keeps them."""
    from .platform import plane_weights
    at = plane_weights(xy, vs, rim)
    if at is None:
        return []
    zero = dict(at(field.x0, field.y0))
    rows: list[Row] = []
    for x, y, low, high in field.feet:
        terms = tuple((v, k - zero[v]) for v, k in at(x, y))
        rows.append(Linear(tuple((v, -k) for v, k in terms), None, -low - tol, src))
        if math.isfinite(high):
            rows.append(Linear(terms, None, high - tol, src))
    return rows


def pad_slope_ceiling(planar: PlanarMap, law: Law, airport: Airport) -> list[Row]:
    """THE HARD 1 % TILT CEILING (owner RULINGS 2026-09-09c): the same
    pairs at ``emit.within_shape.pad_slope_max``, a constraint of the
    design solve's active set (``[design] hard_rulings``).

    IT CARRIES NO PER-FOOT RELIEF (owner RULINGS 2026-09-12u, spec §30
    (1)) — see :func:`_pad_rows`; a SLOPED base's PLANE it does carry
    (2026-11-19o (1): the 1 % is measured from the authored plane,
    ``pad_relief.pad_slope_offsets``).  The rim strip ties stay on the
    level plane (no sloped pad has met one)."""
    cap = float(law.tables.emit.within_shape.pad_slope_max)
    ruling = CEILING_RULING + " (owner 2026-09-09c; no authored relief 2026-09-12u)"
    rows = _pad_rows(planar, law, cap, ruling, airport, relief=False)
    rows.extend(_sloped_plane_rows(planar, law, airport))
    # spec §63: the rim strip lies in the pad's plane (:func:`rim_strip_ties`)
    rows.extend(Diff(v, r, cap, d, Source(GEN, ruling, (f"vertex:{v}", "rim_strip")))
                for v, (r, d) in sorted(rim_strip_ties(planar, law).items()))
    return rows


def frontage_contacts(planar: PlanarMap, law: Law
                      ) -> list[tuple[int, int, int, float, float, int]]:
    """THE NEAR-MISS FRONTAGE PAIRS as data: ``(soft endpoint, nearest
    pad vertex, pad face, distance to the pad polygon, apron cap, soft
    face)`` per
    fired endpoint (module rule below; :func:`frontage_near_miss` mints
    the rows, ``routes`` the pad's CONTACT edge — RULINGS 2026-09-05ab:
    a pad attaches to the route graph at its contact, the frontage
    row's apron vertex).  A soft endpoint fires once per pad."""
    vw = view(planar, law)
    bp = law.tables.structures.building_pad
    near = bp.frontage_near_miss_m
    cap = role_cap(law, "apron")
    if cap is None or near <= 0.0:
        return []
    budget = cap.longitudinal
    rigid = rigid_roles(law)
    pads: list[tuple[int, Polygon, list[int]]] = []
    pad_vertices: set[int] = set()
    for f in vw.faces_of_role(rigid):
        ring = vw.rings[f.id]
        if len(ring) < 3:
            continue
        poly = Polygon([vw.xy[v] for v in ring],
                       [[vw.xy[v] for v in h] for h in vw.holes[f.id] if len(h) >= 3])
        if poly.is_empty:
            continue
        verts = list(ring)
        for h in vw.holes[f.id]:
            verts.extend(h)
        if is_collar_ref(f.ref):
            # unit-platform spec §3 P8: the frontage reads the OUTER rim —
            # a collar's platform ring (its hole) is C inside the pad
            # (``platform_collar_max_m`` since 10-02v (5)) and no
            # frontage's nearest pad vertex (MEASURED at HECA
            # ``building200``: the near-miss row re-footed on the platform
            # ring left stage 1 and moved the junction corner 0.149 m)
            inner = {v for q, g in planar.faces.items()
                     if g.ref == platform_ref_of(f.ref) and g.role == f.role
                     for r_ in [vw.rings[q], *vw.holes[q]] for v in r_}
            verts = [v for v in verts if v not in inner] or verts
        pads.append((f.id, poly, verts))
        pad_vertices.update(verts)
    if not pads:
        return []
    tree = STRtree([p[1] for p in pads])
    # A PAD NEVER FRONTS ACROSS A SHAPE JOINT (RULINGS 2026-09-06n, 08k): a
    # pad belongs to its own shape (``planar.shape_of_face``, the majority
    # label); a soft face of another shape across the joint is no frontage
    grp = planar.shape_of_face
    out: list[tuple[int, int, int, float, float, int]] = []
    for f in vw.faces_of_role(tuple(bp.frontage_soft_roles)):
        for ring in [vw.rings[f.id], *vw.holes[f.id]]:
            n = len(ring)
            if n < 3:
                continue
            spoly = Polygon([vw.xy[v] for v in ring])
            if spoly.is_empty:
                continue
            cand = tree.query(spoly, predicate="dwithin", distance=near)
            if len(cand) == 0:
                continue
            for pi in cand:
                pid, ppoly, pverts = pads[int(pi)]
                gp, gf = grp.get(pid), grp.get(f.id)
                if gp is not None and gf is not None and gp != gf:
                    continue
                pset = set(pverts)
                fired: set[int] = set()
                for i in range(n):
                    a, b = ring[i], ring[(i + 1) % n]
                    if a in pset or b in pset:
                        continue        # identity reconciles that corner
                    if LineString([vw.xy[a], vw.xy[b]]).distance(ppoly) > near:
                        continue
                    for e in (a, b):
                        if e in pad_vertices or e in fired:
                            continue
                        fired.add(e)
                        x, y = vw.xy[e]
                        d = float(ppoly.distance(Point(x, y)))
                        j = min(pverts, key=lambda v: exact.sq(vw.xy[v][0] - x)
                                + exact.sq(vw.xy[v][1] - y))
                        out.append((e, j, pid, d, budget, f.id))
    return out


def frontage_near_miss(planar: PlanarMap, law: Law, airport: Airport
                       ) -> list[Row]:
    """THE NEAR-MISS FRONTAGE LAW (Appendix A §1 ``frontage_near_miss``;
    RULINGS 2026-08-08, cycle-5 instrument-fix item 6; v1
    ``near_miss_building_frontage_edges`` / ``check_grade._check_frontage_
    near_miss``, the one reader).  A pad outline and the soft pavement it
    fronts can be offset by a sub-metre SOURCE mismatch (SPJC building29
    vs its SW apron: 0.68 m — a DSF facade against an apt.dat apron),
    leaving a sliver no identity join closes.  The frontage binds ACROSS
    it: for a ``frontage_soft_roles`` ring edge within
    ``frontage_near_miss_m`` of a pad, with BOTH endpoints unshared with
    that pad, each endpoint unshared with ANY pad holds
    ``|z_endpoint − z_pad(nearest pad vertex)| ≤ apron cap · d`` with
    ``d`` its own distance to the pad polygon.  Under 03h the pad is the
    junior side: the row levels the pad by its frontage exactly as a
    shared vertex would, never the apron by the pad."""
    # THE TIERED APRON LAW (RULINGS 2026-09-06w): the budget is the HARD
    # apron cap; the 1 % preference rides beside it (``apron.tiered_rows``)
    from .apron import tiered_rows
    from ..law.tables import role_preferred_cap
    pref = role_preferred_cap(law, "apron")
    pref_l = None if pref is None else pref.longitudinal
    rows: list[Row] = []
    tiers: dict[int, object] = {}
    for e, j, pid, d, budget, fid in frontage_contacts(planar, law):
        f = planar.faces[fid]
        tier = tiers.get(fid)
        if tier is None:
            tier = tiers[fid] = tiered_rows(fid, f.ref, budget, pref_l, GEN)
        rows.extend(tier.rows(e, j, d, Source(
            GEN, "structures.building_pad frontage_near_miss "
            "(2026-08-08; 09-01g weld = value; 03h pads yield)",
            (f"face:{f.id}", f.ref, f"pad:{pid}", planar.faces[pid].ref))))
    return rows

