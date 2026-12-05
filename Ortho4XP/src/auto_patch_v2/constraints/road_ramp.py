"""§37 (6) THE ROAD RAMP'S ROWS (Fable 2026-09-13; owner RULINGS
2026-09-13j item 5, ruled 2026-09-13aj).

The DERIVATION is ``airport/road_ramp.py`` — it reads the DEM along the
road's own route, which is an M1 producer's job (M0 §1: a constraints
module imports ``law`` and ``model`` only) — and the pipeline publishes it
as ``PlanarMap.road_ramp_z``.  THIS module is the generator: one DESIGN
TARGET per governed vertex at the design-target weight (``[design] law``,
the weight every law row is priced at) and one HARD CEILING a
``[cockpit] visual_m`` above it, so smoothness can never lift the road
back onto the airside fill — the mechanism 13aj measured holding KCLT's
``dsf:pol51`` +9.71 m above its own ``preferred_road_z`` target with NO
row binding it.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import typing as _t

from ..geom import exact
from ..geom.ramp_grade import built_grade, grade_envelope, least_grade
from ..law import Law
from ..law.tables import family
from ..model.airport import Airport
from ..model.constraints import Band, ConstraintSet, Linear, Pin, Row, Source
from ..model.planar import PlanarMap
from .edge_floor import seat_pair
from .mouth_back import road_climb
from .public_road_release import contact_cap, steep_vertex_caps

__all__ = ["GEN", "RULING", "RULING_CEILING", "JOIN_RULING",
           "CONTACT_RULING", "road_ramp_rows", "road_join_rows",
           "road_contact_rows", "reach_seed_rewrite", "BANK_RULING",
           "between_levels_rewrite", "airside_joins", "welded_join_release",
           "terrace_rewrite", "terrace_profile", "wall_terrace_rows",
           "wall_release", "pad_weld_release", "WALL_LOT_RULING", "WALL_STEP_RULING"]

GEN = "road_ramp"
#: The ruling HEAD of the DESIGN TARGET (everything before the first
#: parenthesis is what ``solve.design.ruling_head`` reads).
RULING = ("roads.groundside_road ramp to the DEM "
          "(owner 2026-09-13j item 5; spec §37 (6))")
#: The ruling HEAD of the HARD CEILING — registered in ``[design]
#: hard_rulings``, so the ceiling is a CONSTRAINT of the active set and
#: not one more weight in the contest the objective already won (13aj).
RULING_CEILING = ("roads.groundside_road ramp ceiling "
                  "(owner 2026-09-13j item 5; spec §37 (6))")
#: §37 (9) THE COVERAGE-EDGE JOIN's ruling head (owner RULINGS
#: 2026-09-13be): the patch's road takes the CORE ribbon's altitude where
#: its way leaves the coverage — an EQUALITY, because the two surfaces are
#: one road and the pilot drives across the join.
JOIN_RULING = ("roads.coverage_edge join "
               "(owner 2026-09-13be; spec §37 (9))")
#: §37 (10) (1) THE AIRSIDE CONTACT WITHIN REACH (owner RULINGS
#: 2026-09-13cs item 5): a ONE-WAY hard ceiling against the airside
#: edge's OWN columns — the road ramps away from the level the solve
#: gives that face, and never pulls it (airside is king).
CONTACT_RULING = ("roads.groundside_road airside contact "
                  "(owner 2026-09-13cs item 5; spec §37 (10))")


def _run_grade(level: float, ends: _t.Iterable[tuple[float, float]],
               design: float, cap: float, lane: float) -> float:
    """THE GRADE A STAGE-2 RAMP IS BUILT AT (owner RULINGS 2026-10-09c
    (2b); ``geom/ramp_grade``): ``ends`` is ``(distance from the level the
    road leaves, the level that stands there)`` at each END of its run.
    The design grade, unless the road would then stand off one of them —
    then the smallest grade that brings it to every end, and the cap where
    even the cap does not.  An end inside one lane width asks nothing."""
    need = max((least_grade([(d, t - level)]) or 0.0 for d, t in ends if d >= lane),
               default=0.0)
    return built_grade(need, design, cap) or cap


def _link_level(straight: float, fl: float | None, depth: float,
                ends: _t.Iterable[tuple[float, float]], g: float) -> float:
    """#1678: a run LINKED between two bordered stations continues the cut
    terrace of the pavements it joins, never deeper: it is straight between
    their levels wherever that line stands no more than ``depth`` — the
    end terraces' own cuts (their target ``floor`` less their level),
    tapered straight between the two ends as the level is — under the
    road's own target ``fl``; under that, the line
    is cutting through relief no structure states, so the road climbs toward
    ``fl - depth`` at the built grade ``g`` from each end, as a bare exit
    climbs (RULINGS 2026-10-03b: a run bordering no airside pavement climbs
    from the last bordered level).  A DIP is :func:`_link_dips`'."""
    if fl is None or straight >= float(fl) - depth:
        return straight
    reach = min(z + g * d for d, z in ends)
    return max(straight, min(float(fl) - depth, reach))


def _link_dips(items: _t.Sequence[tuple[float, int]], known: _t.Sequence[tuple[float, float]],
               floor: _t.Mapping[int, float], g: float) -> dict[int, float]:
    """#1964: THE DIP UNDER A LINKED RUN.  Per run between two bordered
    stations ``known[i - 1]`` / ``known[i]`` of one route, the ``g``-Lipschitz
    upper envelope (:func:`~..geom.ramp_grade.grade_envelope`) of the two
    end levels and the linked vertices' own targets ``floor`` — the road
    leaving each end at the built grade and following its own ground
    between, never falling faster than ``g``.  Where that stands UNDER the
    straight line between the two levels the ground falls away under the
    line, and the run borders no pavement there: it is BARE terrain
    (RULINGS 2026-10-03b), so the road descends to it rather than ride the
    line over it on a fill.  MEASURED KBTV (#1964, ``dsf:pol227`` /
    ``small_roads:-428``): linked 375 m between two touches of apron
    ``pav52`` at 91.47 / 91.52 m, the road stood straight at 91.45 m over
    lidar falling to 84.1 m — 5.2 m over its ground at the owner's point and
    1.4 m over the taxiway beside it, a ridge.  ``{v: envelope}`` for every
    linked vertex with a target."""
    out: dict[int, float] = {}
    for i in range(1, len(known)):
        (s0, z0), (s1, z1) = known[i - 1], known[i]
        run = [(s_, v) for s_, v in items if s0 < s_ < s1 and v in floor]
        if not run:
            continue
        ss = [s0, *(s_ for s_, _v in run), s1]
        env = grade_envelope(ss, [z0, *(float(floor[v]) for _s, v in run), z1], g)
        out.update((v, env[s_]) for s_, v in run)
    return out


def _far_end(run: _t.Sequence[tuple[float, float]], lane: float
             ) -> list[tuple[float, float]]:
    """The END of a run of ``(distance, level)``: the vertices within one
    lane width of the farthest."""
    far = max((d for d, _l in run), default=0.0)
    return [(d, t) for d, t in run if d >= far - lane]


def road_ramp_rows(planar: PlanarMap, law: Law, airport: Airport) -> list[Row]:
    """The DESIGN TARGET (a one-vertex equality, priced at ``[design] law``
    with every other law row) and the HARD CEILING (a ``Band`` at
    ``target + [cockpit] visual_m``, hard through ``[design]
    hard_rulings``) for every groundside-road vertex §37 (6) governs.

    Reads ``PlanarMap.road_ramp_z`` — the channel :func:`with_road_ramp`
    publishes in the pipeline's target-channel order.  A map without it
    (an older capture, a probe that skipped the publisher) mints NOTHING,
    exactly as the taxi and apron trends do: the derivation has one site.
    """
    targets = getattr(planar, "road_ramp_z", None) or {}
    if not targets:
        return []
    vis = float(law.tables.emit.cockpit.visual_m)
    rows: list[Row] = []
    # RULINGS 2026-11-30h (3): a road crossing a tunnel mouth's top climbs to it
    climb, governed = road_climb(planar, law)
    for v in sorted(targets):
        if v in governed:
            continue
        t = max(float(targets[v]), climb.get(v, -math.inf))
        ref = next((planar.faces[f].ref for f in planar.vertices[v].incident_faces
                    if planar.faces[f].ref), "")
        src = Source(GEN, RULING, (f"vertex:{v}", ref))
        rows.append(Linear(((v, 1.0),), t, t, src))
        rows.append(Band(v, None, t + vis,
                         Source(GEN, RULING_CEILING, (f"vertex:{v}", ref))))
    return rows


def road_contact_rows(planar: PlanarMap, law: Law, airport: Airport
                      ) -> list[Row]:
    """§37 (10) (1): for every road vertex whose route END contacts an
    airside face within ``[road_contact] contact_reach_m``, TWO rows, the
    contact read from both sides

        ``z[v] - (1-u)·z[a] - u·z[b] <= cap · s``   (the ceiling)
        ``z[v] - (1-u)·z[a] - u·z[b] >= -cap · s``  (its mirror, the floor)

    — the road stands within its own longitudinal cap of the AIRSIDE
    EDGE's own level after ``s`` metres of route from the contact.  At the
    contact itself (``s = 0``) that is the airside's level exactly.

    THE FLOOR (lane lrc37): §37 (10) C1 withdraws the §37 (6) DEM target
    over the end group, so with the ceiling alone nothing held the end UP —
    it hung from its neighbours and sank under both its contact and its
    ground (test-550 replays: KBNA 29 ends > 0.5 m under both, worst
    -3.40 m at ``small_roads:-383``; KDEN 58, -4.23 m; KMCI 58, -3.91 m).
    The mirror is the same row read from below, at the same weight, under
    the same ruling and the same lag; the DEM target stays withdrawn
    (C1 arm 3, HECA ``route0``'s 0.70 m weight contest).

    ONE-WAY (``follows=(v,)``, the ruling registered in ``[design]
    one_way_rulings``): the road vertex keeps its column, the two airside
    vertices enter the right-hand side lagged, so a road can never lift or
    sink the pavement it meets — AIRSIDE IS KING.

    NOT HARD, and the reason is MEASURED, not preference: ``solve/design``
    carries ONE ``shift`` vector, and the augmented Lagrangian's
    ``shift[hard_i] = mu / rho`` OVERWRITES the one-way lag of any row
    that is in both registers — the row then reads ``z[v] <= cap·s -
    mu/rho`` with its leaders GONE.  Registered in both, this row drove
    HECA's roads to ``z - DEM = -108 m`` and minted 63,170 within-shape
    rows (arm 2).  It is priced at the law weight with every other law
    row; the §37 (6) ramp ceiling above it stays the hard one.

    Reads ``PlanarMap.road_contact_edge``; a map without the channel mints
    nothing (the derivation has one site)."""
    edges = getattr(planar, "road_contact_edge", None) or {}
    if not edges:
        return []
    cap = contact_cap(law)
    if cap is None:
        return []
    rows: list[Row] = []
    for v in sorted(edges):
        a, b, u, s = edges[v]
        ref = next((planar.faces[f].ref for f in planar.vertices[v].incident_faces
                    if planar.faces[f].ref), "")
        terms = ((v, 1.0), (a, -(1.0 - u)), (b, -u))
        src = Source(GEN, CONTACT_RULING, (f"vertex:{v}", ref))
        rows.append(Linear(terms, None, cap * float(s), src, follows=(v,)))
        rows.append(Linear(terms, -cap * float(s), None, src, follows=(v,)))
    return rows


#: OWNER RULINGS 2026-10-03c (#291): the LOT AT A WALL'S FOOT follows its
#: building's pad — registered in ``[design] one_way_rulings`` (the lot
#: vertex follows, the pad leads: the lot never lifts or sinks the pad).
WALL_LOT_RULING = ("structures.wall_terrace lot level "
                   "(owner 2026-10-03c; issue #291)")


#: OWNER RULINGS 2026-10-15a (2) (#715; issue #507): THE STEP ACROSS A
#: RETAINING WALL IS THE WALL — the ground below never stands more than the
#: wall's height under the level above (one-way: the lower vertex follows).
WALL_STEP_RULING = ("structures.wall_terrace step "
                    "(owner 2026-10-15a (2); issues #715, #507)")


def wall_terrace_rows(planar: PlanarMap, law: Law, airport: Airport) -> list[Row]:
    """OWNER RULINGS 2026-10-03c: per declared wall terrace
    (``PlanarMap.road_terrace['wall']``, derived once by
    ``airport/road_ramp.wall_terraces``), one ONE-WAY row per lot vertex at
    the wall's foot, ``z[lot] - z[pad] = 0`` at the law weight — the lot is
    graded flat to its building's level (the pad leads, ``follows=(lot,)``).
    The lot's and the pad's columns are groundside / pad (stage 2), so the
    row is stage 2's and the airside is untouched.  A map without the
    channel mints nothing."""
    walls = (getattr(planar, "road_terrace", None) or {}).get("wall") or {}
    rows: list[Row] = []
    seen: set[int] = set()
    for k in sorted(walls):
        rec = walls[k]
        for lv, pv in rec.get("pairs") or ():
            if lv in seen:
                continue
            seen.add(lv)
            rows.append(Linear(((int(lv), 1.0), (int(pv), -1.0)), 0.0, 0.0,
                               Source("wall_terrace", WALL_LOT_RULING,
                                      (f"vertex:{lv}", str(rec.get("label", "")))),
                               follows=(int(lv),)))
    rows.extend(_wall_step_rows(planar, walls))
    rows.extend(_foot_lot_rows(walls))
    return rows


def _foot_lot_rows(walls: _t.Mapping[int, _t.Mapping]) -> list[Row]:
    """#1952 (R5): a lot at the foot of a wall whose low side the pack's
    sheets name is flat AT THAT FOOT — one ``Band`` per lot vertex at the
    level ``airport/road_ramp.lots_at_foot`` read (``foot_lots``), the
    foot row's own ruling (10-03c: the ground is flattened out to the
    bottom of the wall)."""
    rows: list[Row] = []
    seen: set[int] = set()
    for k in sorted(walls):
        rec = walls[k]
        for v, z in sorted((rec.get("foot_lots") or {}).items()):
            if int(v) in seen:
                continue
            seen.add(int(v))
            rows.append(Band(int(v), float(z), float(z),
                             Source("wall_terrace", WALL_FOOT_RULING,
                                    (f"vertex:{v}", str(rec.get("label", ""))))))
    return rows


def _wall_step_rows(planar: PlanarMap, walls: _t.Mapping[int, _t.Mapping]) -> list[Row]:
    """15a (2): at a wall that RETAINS ITS HEIGHT (a road among its lower
    vertices: ``airport/road_ramp.wall_terraces`` admits one only there),
    one ONE-WAY floor per lower vertex, ``z[lower] - z[upper] >= -h``
    against its nearest upper vertex — the step across the line is at most
    the wall (the publication declares ``min(h, emitted)``).  MEASURED KATL
    (harness ``katlwall_KATL2``): without it the step at ``muro_concreto5``
    read 11.155 m over a 10.65 m wall.

    A VERTEX HELD AT A NAMED FOOT TAKES NO STEP FLOOR (#1952): a lower
    vertex carrying a foot Band in ANY wall record (``foot_lots``,
    :func:`_foot_lot_rows`) is at the foot the pack names; a floor against
    an upper vertex at a pad or apron over it (MEASURED KMCI: 304.74-304.85
    m over a 3.81 m wall, floor 300.93 m) would lift it off that foot."""
    held = {int(v) for r in walls.values() for v in (r.get("foot_lots") or {})}
    rows: list[Row] = []
    for k in sorted(walls):
        rec = walls[k]
        up, lo = list(rec.get("upper") or ()), list(rec.get("lower") or ())
        if not up or not lo or not rec.get("retains"):
            continue
        h = float(rec.get("height_m") or 0.0)
        for lv in lo:
            if int(lv) in held:
                continue
            x, y = planar.vertices[lv].xy
            uv = min(up, key=lambda q: (exact.hypot(planar.vertices[q].xy[0] - x,
                                                   planar.vertices[q].xy[1] - y), q))
            rows.append(Linear(((int(lv), 1.0), (int(uv), -1.0)), -h, None,
                               Source("wall_terrace", WALL_STEP_RULING,
                                      (f"vertex:{lv}", str(rec.get("label", "")))),
                               follows=(int(lv),)))
    return rows


#: The ruling of the raw-ground row on zone ground beyond a declared wall.
BEYOND_WALL_RULING = ("zones.adjacent_ground beyond the wall "
                      "(owner RULINGS 2026-10-15g (B): the zone goes straight to DEM)")
#: The ruling of the wall-top row on a wall slope's face vertex (#1661).
WALL_TOP_RULING = ("zones.adjacent_ground at the wall's top (owner RULINGS "
                   "2026-10-29a Q299 (a): the hill grades to the wall object's top as it sits)")
#: The ruling of the wall-foot row on a wall slope's lower-face vertex (#1662).
WALL_FOOT_RULING = ("zones.adjacent_ground at the wall's foot (owner RULINGS "
                    "2026-10-03c: terrain is flattened out to the bottom of the wall; "
                    "2026-10-27h Q188)")
#: The generators whose rows tie a ground vertex to its pavement foot — the
#: zone law (``constraints/zones``) and the runway end profile
#: (``constraints/strips``) — released across a declared wall either way.
_ZONE_LAW_GENERATORS = frozenset({"zones", "strips"})


def wall_release(planar: PlanarMap, law: Law, cs: ConstraintSet
                 ) -> tuple[ConstraintSet, dict[str, _t.Any]]:
    """OWNER RULINGS 2026-10-03c (#291): THE WALL IS THE STEP — between
    §20b's stages, every stage-2 pair row (``Diff``, multi-term ``Linear``)
    whose vertices STRADDLE a declared wall terrace's line (two of them on
    either side, the segment between them crossing the wall) is withdrawn:
    the step across the wall is the declared ``wall_terrace`` joint's
    (``pipeline/publication.wall_terrace_joints``), not a grade the road or
    the lot must climb.  Only the wall's own line is read — a row that does
    not cross it is untouched.

    MEASURED HECA arm (sw1018 capture): ``route3``'s kerb is shared with
    lot ``dsf:objpav394`` and ``metal_strip_2.obj`` comp 117 stands 0.8 m
    inside the lot edge; with the terrace target at the apron level
    (104.02 m) the road held at 101.89 m — the road-family longitudinal
    pairs and the lot's within-shape pairs across the wall to lot vertices
    at 100.8 m priced the 3.1 m wall as a grade."""
    walls = (getattr(planar, "road_terrace", None) or {}).get("wall") or {}
    rep: dict[str, _t.Any] = {"walls": len(walls), "released": 0}
    if not walls:
        return cs, rep
    from shapely.geometry import LineString, Point, Polygon
    from shapely.strtree import STRtree
    polys = []
    for _k, r in sorted(walls.items()):
        if len(r.get("line") or ()) >= 4:
            g = Polygon(r["line"])
            polys.append(g if g.is_valid else g.buffer(0.0))
    if not polys:
        return cs, rep
    ltree = STRtree(polys)
    reach = max(max(r["height_m"] for r in walls.values()) * 4.0, 20.0)
    zone = STRtree([g.buffer(reach) for g in polys])
    near = {v for v, vx in planar.vertices.items()
            if len(zone.query(Point(vx.xy), predicate="intersects"))}
    xy = {v: planar.vertices[v].xy for v in near}

    # only a pair with its LOW end on a wall's lot side is the wall's step
    # (a road's own longitudinal chord past a bent wall is not)
    low = {v for r in walls.values() for v in (r.get("lower") or ())}

    def crosses(vs, any_side: bool = False) -> bool:
        vs = [v for v in vs if v in xy]
        for i, a in enumerate(vs):
            for b in vs[i + 1:]:
                if not any_side and (a in low) == (b in low):
                    continue
                seg = LineString([xy[a], xy[b]])
                if len(ltree.query(seg, predicate="intersects")):
                    return True
        return False
    diffs = []
    for r in cs.diffs:
        if r.source.generator == "wall_terrace":
            diffs.append(r)             # the wall's own rows ARE the step
            continue
        if r.a in xy and r.b in xy and crosses((r.a, r.b)):
            rep["released"] += 1
            continue
        diffs.append(r)
    linears = []
    beyond: set[int] = set()        # zone ground released across a wall
    # #1139: a RETAINING wall splits the adjacent ground — the pavement's
    # side is flat at its edge, the far side (an overhanging edge included)
    # is released (``constraints/wall_zone``)
    from .wall_zone import retaining_lines, split
    held = retaining_lines(walls)
    tops = _wall_levels(planar, held, xy)   # wall-slope ground at top / foot
    # a wall that joins a lower level holds its foot strip at the level
    # (``planar/low_extent._join_walls``, #1306): not at its foot, not at DEM
    from .platform import landing_vertices
    lands = getattr(getattr(planar, "registries", None), "landings", None) or {}
    levelled = {v for r, vs in (landing_vertices(planar).items() if lands else ())
                if lands[r].get("wall_strips") for v in vs}
    tops = {v: t for v, t in tops.items() if v not in levelled}
    rep["zone_flat"] = 0
    pave = frozenset(r for r, spec in law.tables.precedence.roles.items()
                     if spec.value and spec.side == "airside")

    def paved(v: int) -> frozenset:
        return frozenset(planar.faces[f].ref for f in planar.vertices[v].incident_faces
                         if planar.faces[f].role in pave)
    face_poly: dict[int, _t.Any] = {}

    def paved_area(r):
        from shapely.ops import unary_union
        fids = sorted({f for v, _c in r.terms if v != r.follows
                       for f in planar.vertices[v].incident_faces
                       if planar.faces[f].role in pave})
        for f in fids:
            if f not in face_poly:
                face = planar.faces[f]
                g = Polygon([planar.vertices[v].xy for v in planar.ring_vertices(face.ring)],
                            [[planar.vertices[v].xy for v in planar.ring_vertices(h)]
                             for h in face.holes])
                face_poly[f] = g if g.is_valid else g.buffer(0.0)
        return unary_union([face_poly[f] for f in fids]) if fids else None
    for r in cs.linears:
        vs = [v for v, _c in r.terms]
        if r.source.generator in _ZONE_LAW_GENERATORS and r.follows in tops:
            rep["released"] += 1        # the wall's top holds it (#1661)
            continue
        if held and r.source.generator in _ZONE_LAW_GENERATORS and \
                all(v in xy for v in vs):
            side, kept = split(r, xy, held, paved, paved_area)
            if side == "beyond":
                rep["released"] += 1
                beyond.add(int(r.follows))
                continue
            rep["zone_flat"] += side == "before"
            rep["zone_trimmed"] = rep.get("zone_trimmed", 0) + (
                side is None and kept is not r)
            r = kept
            vs = [v for v, _c in r.terms]
        # THE ZONE STOPS AT THE WALL (08-30l M4; owner RULINGS 2026-10-15g
        # (B): the graded zone goes to raw ground at its edge, and groundside
        # below the step keeps its own grade): a corridor row whose ground
        # vertex stands across a declared wall from its pavement foot is
        # released whichever side holds a road — measured on the #715 twin,
        # the band below the wall held the road 3-4 m over its 92 m ground
        zone_row = r.source.generator in _ZONE_LAW_GENERATORS
        # (an edge bridge's road deck is the bridge's slab, level with the
        # airside across the walled mouth it spans: ``constraints/edge_deck``)
        if r.source.generator not in ("wall_terrace", "edge_deck") and len(vs) >= 2 and \
                sum(v in xy for v in vs) >= 2 and crosses(vs, any_side=zone_row):
            rep["released"] += 1
            if zone_row and isinstance(r.follows, int):
                beyond.add(int(r.follows))
            continue
        linears.append(r)
    if not rep["released"] and not tops:
        return (_dc.replace(cs, linears=tuple(linears))
                if rep["zone_flat"] or rep.get("zone_trimmed") else cs), rep
    # ...and that ground IS the raw DEM (15g (B): "let it go straight to DEM
    # after that"): a released zone vertex no other face shares is held at
    # its DEM sample at the law's weight — the weak §23 datum alone left the
    # band's outer ring 1.4-5 m over the twin's lower ground, and the road
    # between them pulled up to it
    shared = {v for f in planar.faces.values() if f.role != "graded_strip"
              for ring in (f.ring, *f.holes) for v in planar.ring_vertices(ring)} \
        if beyond else set()
    bands = list(cs.bands)
    dem = {v: float(planar.vertices[v].dem_z) for v in beyond - shared
           if planar.vertices[v].dem_z is not None and v in xy}
    from .wall_zone import foot_ground
    for v, dz in sorted(foot_ground(dem, xy, held).items()):
        if v in levelled:
            continue
        bands.append(Band(v, dz, dz,
                          Source("wall_terrace", BEYOND_WALL_RULING, (f"vertex:{v}",))))
    rep["beyond_wall_ground"] = len(bands) - len(cs.bands)
    # #1661 (Q299 (a)) / #1662: the wall slope's face vertices at the wall's
    # top (upper face) or its foot (lower face)
    seated = _reseat_seats(planar, law, held)
    faces: dict[int, list] = {}
    for v, (tz, ruling) in sorted(tops.items()):
        if v in beyond:
            continue
        src = Source("wall_terrace", ruling, (f"vertex:{v}",))
        if tz is None:
            # 2120-W3 F1: a retaining block's fill rides its upper face
            row = _fill_row(held, v, xy, faces, src)
            if row is None:
                rep["fill_unanchored"] = rep.get("fill_unanchored", 0) + 1
            else:
                linears.append(row)
                rep["fill_face_rows"] = rep.get("fill_face_rows", 0) + 1
            continue
        got = _seated_top(held, seated, xy[v]) if ruling == WALL_TOP_RULING else None
        if got is None:
            bands.append(Band(v, tz, tz, src))
            continue
        # #2099 F2 P4b: the top of a re-seated wall is level with its
        # entrance's airside seat, as its skirt is (``constraints/structures``)
        terms, zero = got
        linears.extend(seat_pair(v, (terms, zero - tz), src))
        rep["wall_top_seated"] = rep.get("wall_top_seated", 0) + 1
    rep["wall_top_ground"] = len(bands) - len(cs.bands) - rep["beyond_wall_ground"]
    if rep.get("fill_unanchored"):
        print(f"[wall-zone] STOP 2120-W3 F1: {rep['fill_unanchored']} fill vertices "
              f"of a retaining block found no upper-face vertex (no relative row)")
    return _dc.replace(cs, diffs=tuple(diffs), linears=tuple(linears),
                       bands=tuple(bands)), rep


def _reseat_seats(planar: PlanarMap, law: Law, held: _t.Sequence) -> dict[str, tuple]:
    """#2099 F2 P4b: placement id -> its entrance face's airside seat terms
    (``constraints/airside_top.top_seats``) for every re-seated wall in
    ``held`` whose tunnel has one."""
    want = {w.placement for w in held if getattr(w, "reseat_z", None) is not None}
    if not want:
        return {}
    from .airside_top import top_seat, top_seats
    seats = top_seats(planar, law)
    out: dict[str, tuple] = {}
    for tn in getattr(planar, "structures", ()) or ():
        got = top_seat(seats, tn) if getattr(tn, "portal", "") in want else None
        if got is not None:
            out.setdefault(tn.portal, got[0])
    return out


def _seated_top(held: _t.Sequence, seated: _t.Mapping[str, tuple], p: tuple
                ) -> "tuple[tuple, float] | None":
    """``(seat terms, zero)`` of the re-seated wall in ``held`` whose upper
    face or fill holds ``p`` (``wall_zone.face_top`` / ``fill_top``), when
    its entrance has an airside seat (``seated``); else ``None``."""
    from .wall_zone import face_top, fill_top
    for w in held:
        if w.reseat_z is None or w.placement not in seated:
            continue
        if face_top([w], p) is not None or fill_top([w], p) is not None:
            return seated[w.placement], float(w.reseat_z)
    return None


def _fill_row(held: _t.Sequence, v: int, xy: _t.Mapping[int, tuple],
              faces: dict[int, list], src: Source) -> Linear | None:
    """2120-W3 F1: ``v``'s row to the upper face of the retaining block
    whose fill holds it (``wall_zone.fill_row``); ``faces`` caches each
    block's face vertices by its index in ``held``."""
    from .wall_zone import face_vertices, fill_row, fill_wall
    w = fill_wall(held, xy[v])
    if w is None:
        return None
    k = next(i for i, x in enumerate(held) if x is w)
    if k not in faces:
        faces[k] = face_vertices(w, xy)
    return fill_row(w, v, xy[v], faces[k], src)


def _wall_levels(planar: PlanarMap, held: _t.Sequence, xy: _t.Mapping[int, tuple]
                 ) -> dict[int, tuple[float | None, str]]:
    """#1661 (Q299 (a)) / #1662: every vertex only wall slopes hold
    (``planar/wall_slope``) that stands on a wall's upper face, -> the
    wall's top as it sits there (``wall_zone.face_top``; in its fill,
    ``wall_zone.fill_top``, #1600 -- ``None`` in a retaining block's fill,
    which its upper face carries: ``wall_zone.fill_wall``, 2120-W3 F1), or
    on its lower face, -> its foot (``wall_zone.face_foot``); with the
    row's ruling."""
    from ..model.wall_reach import is_wall_slope_ref
    from .wall_zone import face_foot, face_top, fill_top, fill_wall
    if not any(getattr(w, "top_profile", None) or getattr(w, "foot_profile", None)
               for w in held):
        return {}
    out: dict[int, tuple[float, str]] = {}
    for v, p in xy.items():
        inc = planar.vertices[v].incident_faces
        if not inc or not all(is_wall_slope_ref(planar.faces[f].ref) for f in inc):
            continue
        z = face_top(held, p)
        if z is None and fill_wall(held, p) is not None:
            out[v] = (None, WALL_TOP_RULING)
            continue
        if z is None:
            z = fill_top(held, p)
        if z is not None:
            out[v] = (z, WALL_TOP_RULING)
            continue
        z = face_foot(held, p)
        if z is not None:
            out[v] = (z, WALL_FOOT_RULING)
    return out


def airside_joins(planar: PlanarMap, law: Law) -> frozenset[int]:
    """THE JOINS ON AIRSIDE (lane ``joinyield128``, issue #128 / #143; owner
    RULINGS 2026-09-30be — the apron cap is HARD everywhere — under the free-
    road ruling and airside-is-king: "Why would a road EVER move airside?
    It should be welded to airside"): the §37 (9) join vertices that lie
    on a §20b STAGE-1 (airside pavement) face — on its ring or inside it.

    Such a vertex is AIRSIDE, not road: it takes the airside's solved value
    and the road conforms to it, so it is NOT pinned at the core ribbon's
    level (:func:`road_join_rows` mints no ``Pin`` for it — never in the
    solve, so never in a stage-1 or stage-2 pin yield either).  After the
    solve the pipeline publishes it as a yielded join
    (``emit/road_join.with_pin_yield``'s ``withheld``): the core ribbon
    takes the airside's level there, beyond its budget, like every join
    the ribbon yields (RULINGS 2026-09-27a (10)).

    MEASURED (HECA, capture ``hardhold128``, branch ``rwyband128``): the
    ribbon pinned ``pav37|route3`` v7903 at 99.83 m, 5.62 m over the hard-
    capped apron stage 1 solves there; the stage-1 yield released it to
    94.21 m and stage 2's rewrite (which re-reads the UN-yielded set)
    re-pinned it — a 6.97 m apron|apron cliff at 30.11658, 31.41098."""
    joins = getattr(planar, "road_coverage_join", None) or {}
    if not joins:
        return frozenset()
    from ..law.tables import airside_stage_roles
    air = airside_stage_roles(law)
    return frozenset(
        v for v in joins
        if any(planar.faces[f].role in air
               for f in planar.vertices[v].incident_faces))


def road_join_rows(planar: PlanarMap, law: Law, airport: Airport) -> list[Row]:
    """§37 (9): one ``Pin`` per road vertex at a coverage exit, at the core
    ribbon's own altitude just outside (``PlanarMap.road_coverage_join``,
    derived in ``emit/road_join.py``).  A map without the channel mints
    nothing — the derivation has one site.  A join on AIRSIDE
    (:func:`airside_joins`) mints nothing: the airside's value is its."""
    joins = getattr(planar, "road_coverage_join", None) or {}
    rows: list[Row] = []
    held = airside_joins(planar, law)
    for v in sorted(joins):
        if v in held:
            continue
        ref = next((planar.faces[f].ref for f in planar.vertices[v].incident_faces
                    if planar.faces[f].ref), "")
        rows.append(Pin(v, float(joins[v]),
                        Source(GEN, JOIN_RULING, (f"vertex:{v}", ref))))
    return rows


def reach_seed_rewrite(planar: PlanarMap, law: Law, cs: ConstraintSet,
                       levels: _t.Mapping[int, float]
                       ) -> tuple[ConstraintSet, dict[str, _t.Any]]:
    """THE STAGE-2 REWRITE of the groundside road (§20b's
    ``stage2_rewrite``): the reach seed (27a (11), :func:`_reach_seed`)
    and then the between-levels road (29x, :func:`between_levels_rewrite`)
    — both read stage 1's solved airside levels as constants.  The report
    carries the seed's keys and the between-levels report under
    ``between_levels``."""
    cs, rep = _reach_seed(planar, law, cs, levels)
    # spec 2026-11-25 §3.2 (step 3): a road meeting a two-floor unit's
    # frontage ramps from its groundside floor (``constraints/frontage_ramp``)
    from .frontage_ramp import REPORT_KEY as _FR
    from .frontage_ramp import frontage_ramp_rewrite
    cs, rep[_FR] = frontage_ramp_rewrite(planar, law, cs, levels)
    # 10-03b BEFORE 29x: a ribbon vertex between two pavements at different
    # levels still takes the LOWER one (rule 8 of 30aa: 29x stands)
    cs, rep["terrace"] = terrace_rewrite(planar, law, cs, levels)
    # #2121: a road in its own zone-2 cut follows its ground under the
    # band's ceiling (``constraints/cut_kerb``)
    from .cut_kerb import cut_kerb_rewrite
    cs, rep["cut_kerb"] = cut_kerb_rewrite(planar, law, cs, levels)
    cs, rep["wall_release"] = wall_release(planar, law, cs)
    cs, rep["between_levels"] = between_levels_rewrite(planar, law, cs, levels)
    cs, rep["welded_join"] = welded_join_release(planar, law, cs, levels)
    # LAST: the rewrites above carry every vertex's §37 (6) row as the
    # floor of their profiles, so the rim's rows leave after them
    cs, rep["pad_weld"] = pad_weld_release(planar, law, cs)
    rep["welded_join"] = [*rep["welded_join"], *rep["pad_weld"].pop("joins")]
    # owner RULINGS 2026-10-14n D2 (#709): an apron-edge shelf FILLS, it
    # never cuts — its level rows leave where stage 1's apron stands at or
    # under its ground (``constraints/apron_shelf``)
    from .apron_shelf import shelf_release
    cs, rep["shelf_release"] = shelf_release(planar, law, cs, levels)
    # #1214 round 7: a group's lower level is PINNED at its group's zero
    # read on stage 1's airside (``constraints/group_level``)
    from .group_level import group_level_rewrite
    cs, rep["group_level"] = group_level_rewrite(planar, law, cs, levels)
    free = rep["group_level"].pop("free", None)
    if free:
        rep["stage2_free"] = free
    # #2090 A4, LAST: the AGP groups' datum read on stage 1's levels; every
    # row a group's geometry minted moves by its delta (``constraints/agp_level``)
    from .agp_level import REPORT_KEY, datum_rewrite
    cs, rep[REPORT_KEY] = datum_rewrite(planar, law, cs, levels)
    # #2062 R5: a deck's road run out over the airside lies on the airside
    # once it meets it (``constraints/deck_runout``)
    from . import deck_runout as _dr
    cs, rep[_dr.REPORT_KEY] = _dr.runout_rewrite(planar, law, cs, levels)
    return cs, rep


def pad_weld_release(planar: PlanarMap, law: Law, cs: ConstraintSet
                     ) -> tuple[ConstraintSet, dict[str, _t.Any]]:
    """SPEC §63 (6) RULE B′ (owner RULINGS 2026-10-09j, 2026-10-09d (2)):
    NO ROAD LAW NAMES THE LEVEL OF A VERTEX THE ROAD SHARES WITH A PAD.
    A road welded to a pad's rim (``pads.pad_welded_vertices``) stands at
    the pad's level there — the pad's plane names it — so that vertex's
    §37 (6) design target and hard ceiling and its §37 (9) coverage-edge
    join pin are withdrawn: the ramp starts at the first road vertex OFF
    the rim, which keeps every road row it has.

    A withdrawn join is recorded in :func:`welded_join_release`'s form
    (``stage`` ``"2f"``), so the core ribbon yields to the level the patch
    carries there (``emit/road_join.with_pin_yield``) exactly as to a join
    welded to airside."""
    from .pads import pad_welded_vertices
    rim = pad_welded_vertices(planar, law)
    rep: dict[str, _t.Any] = {"rim_vertices": len(rim), "targets": 0,
                              "ceilings": 0, "joins": []}
    if not rim:
        return cs, rep

    def _at(r: Row, ruling: str) -> bool:
        if r.source.generator != GEN or r.source.ruling != ruling:
            return False
        tag = r.source.inputs[0] if r.source.inputs else ""
        return tag.startswith("vertex:") and int(tag[7:]) in rim
    linears = [r for r in cs.linears if not _at(r, RULING)]
    bands = [r for r in cs.bands if not _at(r, RULING_CEILING)]
    out_pins = [p for p in cs.pins if _at(p, JOIN_RULING) and p.v in rim]
    rep["targets"] = len(cs.linears) - len(linears)
    rep["ceilings"] = len(cs.bands) - len(bands)
    rep["joins"] = [
        {"v": int(p.v), "xy": tuple(float(c) for c in planar.vertices[p.v].xy),
         "pinned_m": round(float(p.z), 4), "z_m": round(float(p.z), 4),
         "excess_m": 0.0, "stage": "2f"} for p in out_pins]
    if not (rep["targets"] or rep["ceilings"] or out_pins):
        return cs, rep
    gone = {id(p) for p in out_pins}
    return _dc.replace(cs, linears=tuple(linears), bands=tuple(bands),
                       pins=tuple(p for p in cs.pins if id(p) not in gone)), rep


def _upper_run(s_: float, ks: _t.Sequence[float], known: _t.Sequence[tuple[float, float]],
               lo_s: float, hi_s: float, ups: _t.Sequence[tuple[float, float]],
               cap: float) -> float | None:
    """The target of the vertex at station ``s_`` on a run that climbs to
    an UPPER PAD's level (:func:`terrace_profile`, spec 2068 A1 (2) (a)),
    or ``None`` off such a run: ``ups`` the route's ``(s, L)`` level
    stations, ``known`` its levelled ``(s, z)`` (``ks`` their stations),
    ``lo_s`` / ``hi_s`` the ends of the floor-pad frontage held flat."""
    import bisect
    i = bisect.bisect_left(ks, s_)
    if 0 < i < len(ks):
        (s0, z0), (s1, z1) = known[i - 1], known[i]
        L = [z for su, z in ups if s0 < su < s1]
        return min(min(L), z0 + cap * (s_ - s0), z1 + cap * (s1 - s_)) if L else None
    if i == 0 and s_ < lo_s:
        L = [(su, z) for su, z in ups if su < lo_s]
        if L and s_ >= min(su for su, _z in L):
            z = min(z for _su, z in L)
            return min(z, known[0][1] + cap * (lo_s - s_))
    if i == len(ks) and s_ > hi_s:
        L = [(su, z) for su, z in ups if su > hi_s]
        if L and s_ <= max(su for su, _z in L):
            z = min(z for _su, z in L)
            return min(z, known[-1][1] + cap * (s_ - hi_s))
    return None


def terrace_profile(terrace: _t.Mapping[str, _t.Mapping],
                    levels: _t.Mapping[int, float],
                    floor: _t.Mapping[int, float], cap: float,
                    anchors: _t.Mapping[int, float] | None = None, *,
                    design: float | None = None, lane: float = 0.0,
                    ceil: _t.Mapping[int, float] | None = None,
                    upper: _t.Mapping[int, float] | None = None,
                    upper_cap: float | None = None,
                    route_caps: _t.Mapping[int, float] | None = None,
                    shared: _t.Mapping[int, tuple[int, float]] | None = None,
                    kerb_ground: _t.Mapping[int, float] | None = None
                    ) -> tuple[dict[int, float], dict[str, _t.Any]]:
    """OWNER RULINGS 2026-10-03b: THE RIBBON'S PROFILE, per route, from
    ``PlanarMap.road_terrace`` (``airport/road_ramp.road_terrace``) and
    stage 1's solved levels.

    * a BORDERED vertex (``foot``) takes its foot's level — the pavement it
      runs beside, read as a stage-1 constant (a one-way weld: the pavement
      leads, nothing airside moves);
    * a run between two bordered stations of ONE route — a pad's frontage,
      or a stretch inside the airport between two pavements — runs
      STRAIGHT between their two levels, cut no deeper under its own target
      than the terraces it joins are cut (that depth tapered straight from
      one end to the other); deeper, the road climbs from each
      end at the built grade (:func:`_link_level`, #1678 — KGCN
      ``small_roads:-67#2``, drawn 1.27 km straight between two aprons, stood
      10 m under its lidar ground); over a DIP — its own ground falling
      away under the line — it descends from each end at the built grade
      and follows that ground (:func:`_link_dips`, #1964);
    * a run beyond the LAST bordered station of its route, past any pad
      frontage that continues it (held flat), is BARE: it climbs from that
      level toward its own §37 (6) target ``floor`` (the road exit, 29y /
      10-02v (1)) — ``clip(floor, L - g·d, L + g·d)``, ``g`` the grade the
      exit is BUILT at: ``design`` (``[road_contact] ramp_grade``; ``cap``
      when not given), steepened toward ``cap`` only where the bare run is
      too short for the design grade to reach the road's target by its end,
      and then by the least grade that does (RULINGS 2026-10-09c (2b),
      :func:`_run_grade`);
    * an ``at_mouth`` vertex (a road at a structure mouth, 06c (5), #1939)
      with its own ``floor`` target is levelled there in place of its
      foot's level (one without a target keeps its foot's);
    * a route with no levelled foot keeps its targets;
    * an ``anchors`` vertex — a §37 (9) COVERAGE-EDGE JOIN, where the core's
      levelled road takes over — is never governed, and every vertex of its
      route reaches it inside ``clip(target, z_a - cap·d, z_a + cap·d)`` —
      AT THE CAP, never the design grade: the clip is two-sided, a pin's
      FEASIBILITY envelope (a road may not stand farther from the join it
      must reach than its cap allows), not a ramp; at the design grade it
      cut a road climbing away from its join on lawful 6-8 % ground down
      to 5 % (spec §37 (6a) (v), RULINGS 2026-10-09d (2); KCLT
      ``road_cross_section`` 767 -> 800).  The join's ramp is the bare
      exit's one-sided run above, its end level the pin.
      MEASURED HECA replay: ``small_roads:-20210`` welded to apron ``pav37``
      at 89.6 m four metres from its join pinned at 96.89 m — a 12.98 m
      hard conflict of the ramp ceiling against the pin).

    * a ``ceil`` vertex's foot level is capped at ``ceil[v]`` (a road a
      RUNWAY borders, :func:`terrace_rewrite`: the runway never lifts it)
      BEFORE the runs beside it are read, so a bare exit climbs from the
      capped level, never the runway's; and a run LINKED to a capped foot
      keeps its own ``floor`` — it is not drawn straight between two
      grounds through the relief between them.  MEASURED on the KATL
      capture (#1631): a road 80 m off 10/28's edge held at its ground
      while the bare runs beside it climbed from the runway's level and
      humped 11-13 m over the level lidar; with the cap alone a linked run
      south of 27L was cut 3-6 m under its ground's hump; with the capped
      feet dropped instead, a reach seed lifted another road 4.5 m.  A foot
      at or below ``ceil[v]`` still brings the road down to it.

    * THE ROAD TO AN UPPER PAD (spec 2068 A1 (2) (a), #2068): ``upper``
      is ``{v: L}`` for every vertex bordered by an upper pad's level
      (``road_terrace``'s ``level``), ``L`` that level.  A run from a
      levelled end toward such a vertex — past the floor-pad frontage held
      flat — climbs at the CAP (RULINGS 2026-10-07b) and never over the
      level: ``min(L, z_e + cap·d)``, from both ends of a linked run (no
      straight link), a 1206 / DSF road's own vertices included on that
      run only (:func:`_upper_run`).  A ``rim`` vertex (on the level) takes
      no target: the level's landing rows hold it.  That linked run alone
      climbs at ``upper_cap`` (owner RULINGS 2026-11-14b: up to 20 %,
      ``[road_contact] upper_pad_road_grade``) when given, else ``cap``.

    * THE ROAD ON STEEP GROUND (owner RULINGS 2026-11-17, #2122):
      ``route_caps`` is ``{route: cap}`` for every route on ground steeper
      than the road cap (``public_road_release.steep_vertex_caps``, the cap
      its rows rise to).  On such a route ``cap`` reads that cap — the bare
      exit steepens toward it and a join's envelope is read at it — so the
      profile asks no more of the rows than they allow, and no less.

    * THE SHARED NODE (owner 2026-11-17T16:38Z, #2122: "the road is only
      anchored to the apron where it touches ... only the shared nodes take
      the apron level"): ``shared`` is ``{v: (route, s)}`` for every road
      vertex on a stage-1 pavement's ring (``road_terrace``'s ``shared``),
      its level ``levels[v]``.  Every vertex of that route with a target
      reaches each shared node inside ``clip(target, z_s - cap·d,
      z_s + cap·d)`` (:func:`_shared_envelope`) — the cap's feasibility
      envelope, as at a coverage join; a vertex it leaves alone keeps its
      own row.  MEASURED LGAV ``small_roads:-780``: freed from apron
      ``pav25``'s level, its own ceiling stood 3.4 m under the shared node
      0.5 m away, and the relaxed hard set moved the apron 0.47 m.

    * THE KERB OF A ROAD LEAVING ITS BAND RUN (owner RULINGS 2026-11-18b,
      #2152): ``kerb_ground`` is ``{band-kerb vertex: its ground}`` on a
      route with a band run (``airport/band_run``).  A kerb carries no
      §37 (6) target, so on the bare exit it reads its ground as the
      target the exit descends to -- the road's edge descends with the
      road, never left to the objective (MEASURED KEGE ``small_roads:-311``:
      the kerbs past the run hung 0.6-1.0 m off the ramp).

    Returns ``{v: target}`` for every vertex it governs and the report."""
    kerb_ground = kerb_ground or {}
    foot = terrace.get("foot") or {}
    rim = terrace.get("rim") or {}
    upper = upper or {}
    gaps: list[float] = []
    ucap = cap if upper_cap is None else float(upper_cap)
    pad = terrace.get("pad") or {}
    own = terrace.get("own") or {}
    station = terrace.get("station") or {}
    rep: dict[str, _t.Any] = {"bordered": 0, "linked": 0, "pad_held": 0,
                              "bare": 0, "unlevelled": 0, "routes": 0,
                              "max_cut_m": 0.0, "max_link_grade": 0.0,
                              "bare_steepened": 0, "max_bare_grade": 0.0,
                              "bare_runs": 0}
    bare: dict[tuple[int, bool], tuple[float, list[tuple[float, int, float]]]] = {}
    anchors = anchors or {}
    lev: dict[int, float] = {}
    ceil = ceil or {}
    capped: set[int] = set()
    rep["ceiled"] = 0
    rep["link_lifted"] = 0
    rep["link_dropped"] = 0
    g0 = cap if design is None else design
    for v, (a, b, u, _ref) in foot.items():
        if a in levels and b in levels:
            lev[v] = (1.0 - u) * float(levels[a]) + u * float(levels[b])
            if v in ceil and lev[v] > float(ceil[v]):
                lev[v] = float(ceil[v])
                capped.add(v)
                rep["ceiled"] += 1
        else:
            rep["unlevelled"] += 1
    # 06c (5), #1939: a road vertex AT A STRUCTURE MOUTH (``road_terrace``'s
    # ``at_mouth``) is levelled at its own §37 (6) target, the mouth's ramp
    for v in terrace.get("at_mouth") or {}:
        if v in floor:
            lev[v] = float(floor[v])
            capped.discard(v)
            rep["at_mouth"] = rep.get("at_mouth", 0) + 1
    by_route: dict[int, list[tuple[float, int]]] = {}
    for v, (r, s_) in station.items():
        by_route.setdefault(int(r), []).append((float(s_), int(v)))
    out: dict[int, float] = {}
    for r, items in sorted(by_route.items()):
        items.sort()
        known = [(s_, lev[v]) for s_, v in items if v in lev]
        kv = [v for _s, v in items if v in lev]
        held = [v in capped for _s, v in items if v in lev]
        if not known:
            continue
        rep["routes"] += 1
        ks = [k[0] for k in known]
        # the pad frontage beyond each end of the levelled stretch, held flat
        lo_s, hi_s = ks[0], ks[-1]
        for s_, v in reversed([it for it in items if it[0] < ks[0]]):
            if v in pad:
                lo_s = s_
            else:
                break
        for s_, v in [it for it in items if it[0] > ks[-1]]:
            if v in pad:
                hi_s = s_
            else:
                break
        import bisect
        dips = _link_dips([it for it in items if it[1] not in lev], known, floor, g0)
        ups = [(s_, upper[v]) for s_, v in items if v in upper and v not in lev]
        for s_, v in items:
            if v in lev:
                out[v] = lev[v]
                rep["bordered"] += 1
                continue
            if v in rim:
                continue        # A1 (2) (b): on the level, its landing rows hold it
            z_up = _upper_run(s_, ks, known, lo_s, hi_s, ups, ucap) if ups else None
            if z_up is not None:
                out[v] = z_up
                rep["upper_run"] = rep.get("upper_run", 0) + 1
                if v in upper:
                    gaps.append(upper[v] - z_up)
                continue
            if v in own and v in pad:
                continue        # #291: a 1206 / DSF road is its pad's frontage
            i = bisect.bisect_left(ks, s_)
            if 0 < i < len(ks) and (held[i - 1] or held[i]) and v in floor:
                out[v] = float(floor[v])        # linked to a capped foot
                rep["linked"] += 1
                continue
            if 0 < i < len(ks):
                (s0, z0), (s1, z1) = known[i - 1], known[i]
                t = (s_ - s0) / (s1 - s0) if s1 > s0 else 0.0
                v0, v1 = kv[i - 1], kv[i]
                c0, c1 = (max(0.0, float(floor[e]) - lev[e]) if e in floor
                          else 0.0 for e in (v0, v1))
                depth = c0 + t * (c1 - c0)
                if dips.get(v, math.inf) < z0 + t * (z1 - z0):
                    out[v] = dips[v]            # #1964: down into the dip
                    rep["linked"] += 1
                    rep["link_dropped"] += 1
                    continue
                out[v] = _link_level(z0 + t * (z1 - z0), floor.get(v), depth,
                                     ((s_ - s0, z0), (s1 - s_, z1)), g0)
                rep["linked"] += 1
                rep["link_lifted"] += out[v] > z0 + t * (z1 - z0) + 1e-9
                if s1 > s0:
                    rep["max_link_grade"] = max(rep["max_link_grade"],
                                                abs(z1 - z0) / (s1 - s0))
                continue
            if v in own:
                continue        # #291: a 1206 / DSF road's unbordered run is its own
            z_e = known[0][1] if i == 0 else known[-1][1]
            d = (lo_s - s_) if i == 0 else (s_ - hi_s)
            if d <= 0.0:
                out[v] = z_e
                rep["pad_held"] += 1
                continue
            fl = anchors.get(v, floor.get(v, kerb_ground.get(v)))  # a join's: its pin's
            if fl is None:
                continue
            bare.setdefault((r, i == 0), (z_e, []))[1].append((d, v, float(fl)))
            rep["bare"] += 1
    route_caps = route_caps or {}

    def _cap(r: int) -> float:
        return max(cap, float(route_caps.get(int(r), cap)))

    for (r_b, _lo), (z_e, run) in sorted(bare.items()):
        g = _run_grade(z_e, _far_end([(d, fl) for d, _v, fl in run], lane), g0, _cap(r_b), lane)
        rep["bare_steepened"] += g > g0 + 1e-9
        rep["bare_runs"] += 1
        rep["max_bare_grade"] = max(rep["max_bare_grade"], g)
        for d, v, fl in run:
            out[v] = min(max(fl, z_e - g * d), z_e + g * d)
    rep["shared"] = _shared_envelope(shared or {}, levels, floor, station,
                                     out, _cap, frozenset(rim))
    by_anchor: dict[int, list[tuple[float, float]]] = {}
    for v, za in anchors.items():
        if v in station:
            r, s_ = station[v]
            by_anchor.setdefault(int(r), []).append((float(s_), float(za)))
            out.pop(v, None)
    rep["anchored"] = 0
    for v in list(out):
        r, s_ = station[v]
        cr = _cap(r)
        for sa, za in by_anchor.get(int(r), ()):
            d = abs(float(s_) - sa)
            t = min(max(out[v], za - cr * d), za + cr * d)
            if abs(t - out[v]) > 1e-9:
                out[v] = t
                rep["anchored"] += 1
    for v, t in out.items():
        fl = floor.get(v)
        if fl is not None and float(fl) - t > rep["max_cut_m"]:
            rep["max_cut_m"] = float(fl) - t
    rep["max_cut_m"] = round(rep["max_cut_m"], 3)
    rep["max_link_grade"] = round(rep["max_link_grade"], 4)
    if gaps:
        # the ARRIVAL GAP: how far under its level the arm arrives (spec 2068 Q3)
        rep["upper_gap_m"] = round(min(gaps), 3)
    return out, rep


def _shared_envelope(shared: _t.Mapping[int, tuple[int, float]],
                     levels: _t.Mapping[int, float], floor: _t.Mapping[int, float],
                     station: _t.Mapping[int, tuple[int, float]],
                     out: dict[int, float], cap_of: _t.Callable[[int], float],
                     skip: _t.AbstractSet[int]) -> int:
    """Clip every target of a route with SHARED NODES into each node's
    cap envelope (:func:`terrace_profile`'s ``shared``), in place in
    ``out``; returns how many targets it changed."""
    ends: dict[int, list[tuple[float, float]]] = {}
    for v, (r, s_) in shared.items():
        if v in levels:
            ends.setdefault(int(r), []).append((float(s_), float(levels[v])))
    n = 0
    for v, (r, s_) in station.items():
        if int(r) not in ends or v in skip or (v not in out and v not in floor):
            continue
        z0 = out.get(v, floor.get(v))
        t, cr = float(z0), cap_of(r)
        for sa, za in ends[int(r)]:
            d = abs(float(s_) - sa)
            t = min(max(t, za - cr * d), za + cr * d)
        if abs(t - float(z0)) > 1e-9:
            out[v] = t
            n += 1
    return n


def _steep_route_caps(planar: PlanarMap, law: Law,
                      station: _t.Mapping[int, tuple[int, float]]) -> dict[int, float]:
    """Route -> the highest cap its vertices' rows rise to on steep ground
    (owner RULINGS 2026-11-17; ``public_road_release.steep_vertex_caps``)."""
    out: dict[int, float] = {}
    for v, g in steep_vertex_caps(planar, law).items():
        if v in station:
            r = int(station[v][0])
            out[r] = max(out.get(r, 0.0), g)
    return out


def _run_kerb_ground(planar: PlanarMap, terr: _t.Mapping[str, _t.Mapping]
                     ) -> dict[int, float]:
    """``{band-kerb vertex: DEM}`` on the routes with a band run (owner
    RULINGS 2026-11-18b; :func:`terrace_profile`'s ``kerb_ground``)."""
    station = terr.get("station") or {}
    routes = {station[v][0] for v in terr.get("band_run") or {} if v in station}
    out: dict[int, float] = {}
    for v in terr.get("kerb") or {}:
        dz = planar.vertices[v].dem_z if v in planar.vertices else None
        if v in station and station[v][0] in routes and dz is not None \
                and math.isfinite(float(dz)):
            out[v] = float(dz)
    return out


def terrace_rewrite(planar: PlanarMap, law: Law, cs: ConstraintSet,
                    levels: _t.Mapping[int, float]
                    ) -> tuple[ConstraintSet, dict[str, _t.Any]]:
    """OWNER RULINGS 2026-10-03b (#100): THE STAGE-2 REWRITE of a ROAD's
    (ribbon, 1206 corridor, DSF page — #291) §37 (6) DESIGN TARGET and HARD
    CEILING to the terrace profile (:func:`terrace_profile`) — called between §20b's stages with
    ``levels`` = stage 1's solved airside columns, so every bordered level
    is a constant and the rows stay stage 2's: AIRSIDE IS UNTOUCHED BY
    CONSTRUCTION.  The target is the vertex's §37 (6) row (``lo = hi =``
    the profile) and the ceiling ``profile + [cockpit] visual_m`` — the
    ceiling FOLLOWS the target down into the cut, so the terrain is cut to
    the road and the road is never held up the hill by its old ceiling."""
    terr = getattr(planar, "road_terrace", None) or {}
    if not terr or not terr.get("station") or not levels:
        return cs, {"governed": 0}
    roles = family(law, "road_cross_section").roles
    cap = contact_cap(law)
    if cap is None:
        return cs, {"governed": 0}
    vis = float(law.tables.emit.cockpit.visual_m)

    def _vertex(src: Source) -> int | None:
        tag = src.inputs[0] if src.inputs else ""
        return int(tag[7:]) if tag.startswith("vertex:") else None

    # a kerb in a road's own zone-2 cut carries a §37 (6) row since #2121
    # (``airport/road_ramp._cut_kerb_ground``); the terrace reads it as the band's
    # kerb it always was — never a floor of its profile
    cut = _cut_kerb(planar, law)
    floor: dict[int, float] = {}
    for r in cs.linears:
        if r.source.generator == GEN and r.source.ruling == RULING:
            v = _vertex(r.source)
            if v is not None and r.hi is not None and v not in cut:
                floor[v] = float(r.hi)
    joins = {p.v: float(p.z) for p in cs.pins
             if p.source.generator == GEN and p.source.ruling == JOIN_RULING}
    # a MEET (``road_terrace``'s ``meet``: the road within a lane width of
    # a groundside lot / pavement page) keeps its own §37 (6) target and anchors
    # the profile like a join — the other road leads there
    for v in terr.get("meet") or {}:
        if v in floor and v not in joins:
            joins[v] = floor[v]
    # a road a RUNWAY borders is never LIFTED to the runway's level (owner
    # 2026-10-19, #951: inside a runway band a road sits at or below the
    # band's grade; sim read 2026-10-28T14:26Z point 6) — the terrace may
    # still bring it down to the runway, as at NLWF's road −1.  The cap is
    # on the bordered LEVEL, so the runs beside it never take the runway's
    # level either (#1631)
    ceil = {v: floor[v] for v in terr.get("runway") or {} if v in floor}
    # a runway-bordered BAND KERB (``kerb``: no §37 (6) row, so no floor)
    # is capped at its own ground: uncapped, it carried the RUNWAY's level
    # into the run linked beyond it, which then ran straight down from the
    # runway to the next pavement — KBWI's ``small_roads:-1013`` past 15R's
    # zone 2 stood 6.4 m over its lidar ground with no row binding it
    for v in terr.get("runway") or {}:
        dz = planar.vertices[v].dem_z if v in planar.vertices else None
        if v not in ceil and dz is not None and math.isfinite(float(dz)):
            ceil[v] = float(dz)
    prof, rep = terrace_profile(
        terr, levels, floor, cap, joins,
        design=float(law.tables.emit.road_contact.ramp_grade),
        lane=float(law.tables.emit.road_profile.lane_width_m), ceil=ceil,
        upper=_upper_levels(planar, law, terr.get("level") or {}, levels),
        upper_cap=float(law.tables.emit.road_contact.upper_pad_road_grade),
        route_caps=_steep_route_caps(planar, law, terr["station"]),
        shared=terr.get("shared") or {}, kerb_ground=_run_kerb_ground(planar, terr))
    # a BAND-KERB vertex (``road_terrace``'s ``kerb``) carries no §37 (6)
    # row.  Inside a RUNWAY's band it gets NO terrace target: a road there
    # beats the band at or below the band's grade (owner 2026-10-19, #951 —
    # "as long as they are at or below the safety area grade they are not
    # interfering with air traffic, and typically they are cut below"); the
    # runway's level as its target pulled KLAX's road 3.85 m up toward the
    # runway end.  A kerb the terrace finds bordered by a TAXIWAY or an
    # APRON gets its terrace level as the same law-weight design target
    # (10-03b: the road takes the pavement it runs beside), never a ceiling
    # — the band's ceiling (``zones.zone_bands``' kerb row) stays the hard
    # one, so the road still stands at or below the band's grade.  Only an
    # AT-GRADE road's kerb is listed (``airport/road_ramp``: 28p (1)'s
    # classes); a public road follows its own ground (20c (39)).  Left
    # without one, the kerb had no level of its own while the run linked
    # beyond it took the taxiway's: MEASURED KEGE ``small_roads:-895``
    # (#1982 / #1983) stood 2.8 m under taxiway pol93 at its weld and 6 m
    # under the band beside it (a trench), its linked run at the taxi level.
    kerb = terr.get("kerb") or {}
    runway = terr.get("runway") or {}
    add = {v: z for v, z in prof.items()
           if v in kerb and v not in floor and v not in runway}
    prof = {v: z for v, z in prof.items() if v in floor}
    rep["runway_not_lifted"] = rep.pop("ceiled")
    rep["governed"] = len(prof) + len(add)
    rep["kerb"] = len(add)
    # A1 (2) (b): an upper pad's level RIM carries no §37 (6) target or
    # ceiling — the level's landing rows hold it
    rim = terr.get("rim") or {}
    rep["rim_dropped"] = 0
    if not prof and not add and not rim:
        return cs, rep
    linears = []
    for r in cs.linears:
        if r.source.generator == GEN and r.source.ruling == RULING:
            v = _vertex(r.source)
            if v in rim:
                rep["rim_dropped"] += 1
                continue
            if v in add:
                continue             # the kerb's terrace level supersedes it (below)
            if v in prof:
                r = _dc.replace(r, lo=prof[v], hi=prof[v])
        linears.append(r)
    for v in sorted(add):
        ref = next((planar.faces[f].ref for f in planar.vertices[v].incident_faces
                    if planar.faces[f].role in roles), "")
        linears.append(Linear(((v, 1.0),), add[v], add[v],
                              Source(GEN, RULING, (f"vertex:{v}", ref))))
    bands = []
    for r in cs.bands:
        if r.source.generator == GEN and r.source.ruling == RULING_CEILING:
            v = _vertex(r.source)
            if v in rim:
                rep["rim_dropped"] += 1
                continue
            if v in add:
                continue             # no ceiling on a terrace kerb (as before #2121)
            if v in prof and r.hi is not None:
                r = _dc.replace(r, hi=prof[v] + vis)
        bands.append(r)
    return _dc.replace(cs, linears=tuple(linears), bands=tuple(bands)), rep


def _upper_levels(planar: PlanarMap, law: Law, level: _t.Mapping[int, str],
                  levels: _t.Mapping[int, float]) -> dict[int, float]:
    """``{v: L}`` over ``road_terrace``'s ``level`` vertices: ``L`` the
    upper pad's level, its block's DATUM COLUMN at stage 1's solved level
    plus the level's ``y`` (``constraints/platform.landing_rows``' row,
    read as a constant).  A level whose block has no solved datum column
    is skipped."""
    if not level:
        return {}
    from ..model.platform import datum_vertices
    lands = planar.registries.landings
    dv = datum_vertices(planar, law, fills=True)
    at: dict[str, float] = {}
    for ref in set(level.values()):
        rec = lands.get(ref) or {}
        d = dv.get(rec.get("block"))
        if d is not None and d in levels:
            at[ref] = float(levels[d]) + float(rec["y"])
    return {v: at[r] for v, r in level.items() if r in at}


def welded_join_release(planar: PlanarMap, law: Law, cs: ConstraintSet,
                        levels: _t.Mapping[int, float]
                        ) -> tuple[ConstraintSet, list[dict]]:
    """THE JOIN WELDED TO AIRSIDE YIELDS TO IT (issue #143 item 2, lane
    ``roadrows143``; owner 2026-09-30 Q-97/Q-100 "Why would a road EVER
    move airside? It should be welded to airside and then grading DEM to
    maintain its cap"; RULINGS 2026-09-27a (10), 2026-10-01a).

    Called between §20b's stages with ``levels`` = stage 1's solved
    airside columns.  A road row welded to airside is ONE-WAY on its
    groundside feet (``roads.road_pair_side``) and never reaches stage 1,
    so stage 1 no longer reads — and no longer yields — a §37 (9) join pin
    standing on such a foot.  Stage 2 holds the airside vertex at stage 1's
    value; a join pin there whose own road row cannot hold against that
    constant (``|row| > bound + hard_tol_m`` with the pin at its ribbon
    value) would leave a constant violated row — the road spike lane
    ``joinyield128`` measured at HECA v28332 (ribbon 100.755 m, 5.3 m from
    apron v7898 at 91.98 m).  That pin is RELEASED to a design target at
    its own value (``solve.pin_yield.release_pins``'s form), so the road
    takes its cap FROM the weld; the record joins the solve's
    ``pin_yield`` and the core ribbon yields to the level the patch
    carries (``emit/road_join.with_pin_yield``).  Only rows whose every
    other foot stage 1 levelled are read — a row through a free groundside
    vertex is the road's own grading problem.

    ONE HOP, and the second hop is an OPEN residual: KCLT's coverage edge
    carries join v10783 0.71 m behind the welded join v10782, never welded
    itself, and it still holds the road 0.88 m over the apron 1.4 m away
    (``pavement_over_road_cap`` at 35.204173, -80.939746).  A reach over
    the road's hard pair rows released it but was REFUTED at HECA: it
    walks rows the §5a LP itself relaxes (``road_cross_section`` 1.12 m
    over a 0.04 m bound at v10443|v10444) and released v10705/v10706 that
    were held lawfully (``hard_conflict`` 113 -> 136).

    Returns the rewritten set and one record per released pin
    (``v``, ``pinned_m``, the worst ``excess`` of its welded rows)."""
    joins = {p.v: p for p in cs.pins
             if p.source.generator == GEN and p.source.ruling == JOIN_RULING}
    if not joins or not levels:
        return cs, []
    tol = float(law.tables.emit.design.hard_tol_m)
    worst: dict[int, float] = {}

    def _feet(fv) -> tuple[int, ...]:
        return (int(fv),) if isinstance(fv, int) else tuple(int(v) for v in fv)

    def _check(v: int, others: _t.Iterable[int], miss: float) -> None:
        if all(o in levels for o in others) and miss > tol:
            worst[v] = max(worst.get(v, 0.0), miss)

    for r in cs.diffs:
        fv = getattr(r, "follows", None)
        if fv is None:
            continue
        for v in _feet(fv):
            if v not in joins:
                continue
            other = r.b if r.a == v else r.a
            if other not in levels:
                continue
            za = float(joins[v].z) if r.a == v else float(levels[r.a])
            zb = float(joins[v].z) if r.b == v else float(levels[r.b])
            _check(v, (other,), abs(za - zb) - float(r.cap) * float(r.d))
    for r in cs.linears:
        fv = getattr(r, "follows", None)
        if fv is None:
            continue
        fs = _feet(fv)
        if len(fs) != 1 or fs[0] not in joins:
            continue
        v = fs[0]
        others = [t for t, _c in r.terms if t != v]
        if not others or not all(o in levels for o in others):
            continue
        val = sum(c * (float(joins[v].z) if t == v else float(levels[t]))
                  for t, c in r.terms)
        miss = max((float(r.lo) - val) if r.lo is not None else 0.0,
                   (val - float(r.hi)) if r.hi is not None else 0.0)
        _check(v, others, miss)
    if not worst:
        return cs, []
    keep = []
    targets = []
    for p in cs.pins:
        if p.v in worst and p.v in joins:
            targets.append(Linear(((p.v, 1.0),), float(p.z), float(p.z),
                                  p.source))
        else:
            keep.append(p)
    recs = [{"v": int(v),
             "xy": tuple(float(c) for c in planar.vertices[v].xy),
             "pinned_m": round(float(joins[v].z), 4),
             "z_m": round(float(joins[v].z), 4), "excess_m": 0.0,
             "welded_miss_m": round(m, 4), "stage": "2w"}
            for v, m in sorted(worst.items())]
    return (_dc.replace(cs, pins=tuple(keep),
                        linears=tuple(cs.linears) + tuple(targets)), recs)


def _reach_seed(planar: PlanarMap, law: Law, cs: ConstraintSet,
                levels: _t.Mapping[int, float]
                ) -> tuple[ConstraintSet, dict[str, _t.Any]]:
    """OWNER RULINGS 2026-09-27a (11) (Q-22): A REACH CONTACT WITHIN ONE
    LANE WIDTH SEEDS THE RAMP FROM STAGE 1's SOLVED APRON LEVEL, LIKE A
    TOUCHING ONE.

    Called BETWEEN §20b's two stages (``solve.design.solve_design``'s
    ``stage2_rewrite``), with ``levels`` = stage 1's solved airside
    columns: for every vertex ``PlanarMap.road_reach_seed`` names
    (``(a, b, u, s)``, published by ``airport/road_ramp.with_road_ramp``)
    the seed is ``z_edge - g * s`` with ``z_edge = (1-u)·L[a] + u·L[b]``
    and ``g`` the grade the ramp is BUILT at — the design grade
    ``[road_contact] ramp_grade``, steepened toward the road cap only where
    the vertices that contact governs end before the design grade has come
    down to their own targets (RULINGS 2026-10-09c (2b), :func:`_run_grade`),
    and the vertex's §37 (6) DESIGN TARGET and HARD CEILING (``+ visual_m``)
    are raised to it where it stands above them — ``max(target, seed)``,
    the same higher envelope a touching mouth makes.  Both terms are
    cap-Lipschitz in the route station, so a section still cannot tilt
    (§37 (8)).  A seed whose edge stage 1 did not level is skipped and
    counted.  Returns the rewritten set and the report (``seeded``,
    ``raised``, ``max_raise_m``, ``unlevelled``)."""
    seed = getattr(planar, "road_reach_seed", None) or {}
    rep: dict[str, _t.Any] = {"seeded": len(seed), "raised": 0,
                              "max_raise_m": 0.0, "unlevelled": 0,
                              "worst": None}
    if not seed:
        return cs, rep
    cap = contact_cap(law)
    if cap is None:
        return cs, rep
    vis = float(law.tables.emit.cockpit.visual_m)

    def _vertex(src: Source) -> int | None:
        tag = src.inputs[0] if src.inputs else ""
        return int(tag[7:]) if tag.startswith("vertex:") else None

    target = {_vertex(r.source): float(r.hi) for r in cs.linears
              if r.source.generator == GEN and r.source.ruling == RULING}
    runs: dict[tuple, list[tuple[float, int]]] = {}
    for v, (a, b, u, s) in seed.items():
        if a not in levels or b not in levels:
            rep["unlevelled"] += 1
            continue
        runs.setdefault((a, b, u), []).append((float(s), v))
    design = float(law.tables.emit.road_contact.ramp_grade)
    lane = float(law.tables.emit.road_profile.lane_width_m)
    lift: dict[int, float] = {}
    rep["steepened"] = 0
    for (a, b, u), run in sorted(runs.items()):
        z_e = (1.0 - u) * float(levels[a]) + u * float(levels[b])
        # a target at or above the contact asks nothing of the ramp
        g = _run_grade(z_e, _far_end([(s, min(z_e, target[v])) for s, v in run
                                      if v in target], lane), design, cap, lane)
        rep["steepened"] += g > design + 1e-9
        for s, v in run:
            lift[v] = z_e - g * s
    if not lift:
        return cs, rep

    linears = []
    for r in cs.linears:
        if r.source.generator == GEN and r.source.ruling == RULING:
            v = _vertex(r.source)
            if v in lift and lift[v] > float(r.hi):
                dz = lift[v] - float(r.hi)
                rep["raised"] += 1
                if dz > rep["max_raise_m"]:
                    rep["max_raise_m"] = dz
                    rep["worst"] = v
                r = _dc.replace(r, lo=lift[v], hi=lift[v])
        linears.append(r)
    bands = []
    for r in cs.bands:
        if r.source.generator == GEN and r.source.ruling == RULING_CEILING:
            v = _vertex(r.source)
            if v in lift and r.hi is not None and lift[v] + vis > float(r.hi):
                r = _dc.replace(r, hi=lift[v] + vis)
        bands.append(r)
    rep["max_raise_m"] = round(rep["max_raise_m"], 4)
    return _dc.replace(cs, linears=tuple(linears), bands=tuple(bands)), rep


#: OWNER RULINGS 2026-09-29x: the one bank from the road's far kerb to the
#: HIGHER pavement's edge.  Its head is ONE-WAY (``[design]
#: one_way_rulings``): the strip vertex follows, the road and the pavement
#: foot lead.  The zone generator's own ``GEN`` so every zone reader sees it.
BANK_RULING = ("zones.adjacent_ground between-levels bank "
               "(owner RULINGS 2026-09-29x, Q-97 (b))")
_ZONE_GEN = "zones"
_ZONE_HEAD = "zones.adjacent_ground"


def between_levels_rewrite(planar: PlanarMap, law: Law, cs: ConstraintSet,
                           levels: _t.Mapping[int, float]
                           ) -> tuple[ConstraintSet, dict[str, _t.Any]]:
    """OWNER RULINGS 2026-09-29x (Q-97 (b), issue #97): A GROUNDSIDE ROAD
    BETWEEN TWO AIRSIDE PAVEMENTS AT DIFFERENT LEVELS TAKES THE LOWER
    PAVEMENT'S LEVEL, AND ONE BANK RISES FROM ITS FAR KERB TO THE HIGHER.

    Between §20b's stages, off ``PlanarMap.road_between_levels``
    (``airport/road_ramp.between_levels``) and stage 1's solved levels:

    * per road vertex, the two feet read ``zA``/``zB``; where they differ
      by more than ``[cockpit] visual_m`` the §37 (6) DESIGN TARGET becomes
      ``min(zA, zB)`` and the HARD CEILING ``min + visual_m``;
    * a strip vertex whose foot is on the HIGHER pavement loses every zone
      row and takes ONE bank row — ``z_s = z_r + (z_foot - z_r)·w/(w+d)``,
      the plane from the road vertex to the pavement edge (the cut-back
      strip lies inside ``w``);
    * a strip vertex on the LOWER side keeps its band (mandatory-down from
      its pavement to the road) and loses only a floor keyed on the HIGHER
      pavement's edge, which would lift it above the road.

    The taxiways are stage 1's constants here: nothing airside moves."""
    bl = getattr(planar, "road_between_levels", None) or {}
    rep: dict[str, _t.Any] = {"road": 0, "applied": 0, "strip_high": 0,
                              "strip_low": 0,
                              "strip_low_dropped": 0, "unlevelled": 0,
                              "max_step_m": 0.0, "bank_over_slope": 0,
                              "max_bank_slope": 0.0}
    road = bl.get("road") or {}
    strip = bl.get("strip") or {}
    rep["road"] = len(road)
    if not road:
        return cs, rep
    vis = float(law.tables.emit.cockpit.visual_m)
    bank = float(law.tables.emit.design.bank_slope)

    def z_of(foot):
        a, b, u, _ref = foot
        if a not in levels or b not in levels:
            return None
        return (1.0 - u) * float(levels[a]) + u * float(levels[b])

    low: dict[int, float] = {}
    high_ref: dict[int, str] = {}
    for r, (fa, fb) in road.items():
        za, zb = z_of(fa), z_of(fb)
        if za is None or zb is None:
            rep["unlevelled"] += 1
            continue
        if abs(za - zb) <= vis:
            continue
        low[r] = min(za, zb)
        high_ref[r] = fa[3] if za > zb else fb[3]
        rep["max_step_m"] = max(rep["max_step_m"], abs(za - zb))
    rep["applied"] = len(low)
    if not low:
        return cs, rep
    high_vs: dict[str, set[int]] = {}
    for f in planar.faces.values():
        ref = f.ref.split("+")[0]
        if ref in set(high_ref.values()):
            high_vs.setdefault(ref, set()).update(
                v for cyc in (f.ring, *f.holes) for v in planar.ring_vertices(cyc))
    high_s: dict[int, tuple] = {}
    low_s: dict[int, str] = {}
    low_plane: dict[int, tuple] = {}
    for s_, (r, foot, w, d) in strip.items():
        if r not in low:
            continue
        if foot[3] == high_ref[r]:
            high_s[s_] = (r, foot, w, d)
        else:
            low_s[s_] = high_ref[r]
            low_plane[s_] = (r, foot, w, d)

    def _vertex(src: Source) -> int | None:
        tag = src.inputs[0] if src.inputs else ""
        return int(tag[7:]) if tag.startswith("vertex:") else None

    linears = []
    for row in cs.linears:
        src = row.source
        if src.generator == GEN and src.ruling == RULING:
            v = _vertex(src)
            if v in low:
                row = _dc.replace(row, lo=low[v], hi=low[v])
        elif (src.generator == _ZONE_GEN
              and src.ruling.split(" (")[0].strip() == _ZONE_HEAD):
            v = _vertex(src)
            if v in high_s:
                continue                      # the bank row replaces the band
            if v in low_s and any(t in high_vs.get(low_s[v], ())
                                  for t, _c in row.terms if t != v):
                rep["strip_low_dropped"] += 1
                continue
        linears.append(row)
    for s_, (r, (a, b, u, _ref), w, d) in sorted(high_s.items()):
        lam = w / (w + d)
        linears.append(Linear(((s_, 1.0), (r, -(1.0 - lam)),
                               (a, -(1.0 - u) * lam), (b, -u * lam)),
                              0.0, 0.0,
                              Source(_ZONE_GEN, BANK_RULING,
                                     (f"vertex:{s_}", f"road:{r}")),
                              follows=s_))
        zf = z_of((a, b, u, _ref))
        if zf is not None:
            sl = abs(zf - low[r]) / max(w + d, 1e-6)
            rep["max_bank_slope"] = max(rep["max_bank_slope"], sl)
            if sl > bank + 1e-9:
                rep["bank_over_slope"] += 1
    rep["strip_high"] = len(high_s)
    # THE LOW SIDE STAYS MANDATORY-DOWN FROM ITS PAVEMENT TO THE ROAD (29x):
    # a CEILING at the plane from the road vertex to the lower foot — both
    # at the lower level.  The zone band cannot state it where the lower
    # pavement carries no zone class (29ad: HECA's ``objpav115`` apron
    # piece), and without it the strip between the road and that apron
    # stood on its DEM 2.14 m above both (measured, replay arm 1 of 29ad).
    for s_, (r, (a, b, u, _ref), w, d) in sorted(low_plane.items()):
        lam = w / (w + d)
        linears.append(Linear(((s_, 1.0), (r, -(1.0 - lam)),
                               (a, -(1.0 - u) * lam), (b, -u * lam)),
                              None, 0.0,
                              Source(_ZONE_GEN, BANK_RULING,
                                     (f"vertex:{s_}", f"road:{r}")),
                              follows=s_))
    rep["strip_low"] = len(low_plane)
    bands = []
    for row in cs.bands:
        if row.source.generator == GEN and row.source.ruling == RULING_CEILING:
            v = _vertex(row.source)
            if v in low:
                row = _dc.replace(row, hi=low[v] + vis)
        bands.append(row)
    rep["max_step_m"] = round(rep["max_step_m"], 3)
    rep["max_bank_slope"] = round(rep["max_bank_slope"], 3)
    return _dc.replace(cs, linears=tuple(linears), bands=tuple(bands)), rep


def _cut_kerb(planar: PlanarMap, law: Law) -> frozenset[int]:
    """The ribbon vertices standing in a road's own zone-2 cut (#2121): the
    band kerb less the kerb a ribbon shares with a band face."""
    kerb = getattr(planar, "band_kerb_vertices", None)
    if kerb is None:
        return frozenset()
    from ..law.tables import airside_stage_roles
    stage1 = airside_stage_roles(law)
    return kerb(stage1) - kerb(stage1, cut=False)
