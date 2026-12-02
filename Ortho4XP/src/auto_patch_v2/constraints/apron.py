"""APRON generator (families ``within_shape`` on aprons and
``apron_lattice_membrane``; RULINGS 2026-08-21b/c/d, 2026-08-24b/c,
2026-08-26).

THE APRON WITHIN-SHAPE POPULATION (2026-08-21c, spec
``apron-within-shape-population``): an apron's strict cap
(``common.roles.apron``) is owed on its MOVEMENT SURFACES — every ring
edge, every chord from a ring vertex to a SPINE vertex (a taxi / road
centreline vertex on the ring) and every FRONTAGE chord from a pad
vertex (a vertex a rigid face shares with the apron: the building seat
the census prices at the strict cap, 2026-08-08 / 09-01g); a
generic interior body chord is law at the interior fan cap
(``common.apron_fan_ramp_max``) out to ``within_shape.apron_body_chord_max_m``
and not a grade path beyond it.  The census gates body chords further by
polygon visibility; v2 prices the superset, which can only be stricter.

CAP BY EDGE PORTION (RULINGS 2026-09-04t-2, refining owner 2026-07-06):
a junction / road / other governed face sharing a LONG EDGE with an
apron takes the apron's cap on the portion ALONG the apron — every pair
inside one contiguous run of ring edges shared with an apron whose
length is at least ``within_shape.apron_edge_portion_min_width_ratio``
face widths (:func:`apron_edge_portions`); a MOUTH (a shorter shared
run: a corridor joining or leaving the apron) keeps the face's own cap,
and so does every pair with a vertex off the run.  v1's oracle applied
the apron cap to the junction's whole body (``grade_graph.
_body_cap_unbounded``); the oracle now follows the same portion rule.

A CHORD STAYS INSIDE ITS FACE (RULINGS 2026-09-05ae(1), the owner's KML
read at 30°07'40.66"N 31°24'45.73"E): a frontage / spine or body chord is
a row ONLY when the straight chord lies entirely inside the apron face —
crossing no hole and no exterior (:func:`geometry.face_cover` at the snap
tolerance, ``shapely.covered_by``).  HECA pav132's 585–770 m frontage
chords left the pavement through the face's hole where a road and a
building stand, and 21 km of the relaxation's 26.5 km of relief rode on
them; the ring edges and the inside chords carry the apron law around
the obstacle.  A dropped chord is counted in ``STATS["chords_outside_
face"]`` (published by ``generate`` under ``apron_within_shape.chords_
outside_face``).  A ring edge is never a chord and is never dropped.

THE TIERED APRON LAW (owner, RULINGS 2026-09-06w; spec ``apron-route-cap``
§3 superseded): every apron row this module prices — ring edges, frontage /
spine chords, body chords under the gate and the 05ae face cover, the
04t-2 edge portions — is HARD at ``common.roles.apron max`` (1.5 % all
directions, ``role_cap``) and CARRIES the ``preferred`` tier (1 %,
``role_preferred_cap``) as a second, PREFERENCE row on the same pair:
``Diff(cap=preferred, soft="apron:<face>:<k>", ceiling=None)`` — one
escalation group PER ROW, so the solver spends grade above 1 % only on
the rows a senior law (the runway's fit, a route's 1.5 %, a pad seat)
needs, and pays for exactly the relief it uses (``solve/assemble.py``
charges ``Weights.preference["apron"] × the largest DEM-fit weight`` per
metre of relief: below the runway family's fit and smoothness, above
every other role's fit).  Two rows, not one, because the relaxation
(``solve/relax.py``) admits only HARD rows and prices a preference row
at its ceiling: the hard row is the one an IIS names and 04t(1) relaxes
above 1.5 %, the preference row (no ceiling) constrains nothing there.
:func:`apron_preference_report` reads the built surface against the
preference: per face the rows over 1 % and the max grade (the sidecar's
``apron_over_preference``, ``why``).  The 5 % back-edge class between
adjacent pads (08-24, 06w (3)) is NOT modelled yet — owed.

AN APRON TIED TO A YIELDED RUNWAY (owner RULINGS 2026-10-10j, spec §50.8,
issue #523): the HARD tier of such a face is the cap ``runway_yield.
derive_taxi`` published for it (``vw.caps``, through ``precedence.
face_cap`` — never a second derivation), and its preference row keeps the
1 % bound but cites :data:`YIELDED_PREFERENCE_RULING`, the head
``solve/design`` prices at ``[design] yielded_preference`` instead of
``law``: the apron still prefers flat (09k) and the preference no longer
outranks a taxiway's cap.  The 04t-2 edge portions read the cap of the
apron each pair runs along (:func:`_portion_caps`).  A map with no
yielded runway mints exactly the rows it always did.

UNDER A PAD ON AN AUTHORED SLOPED PLANE (owner RULINGS 2026-11-19q (1),
#2184): a pair with both ends on ONE such pad — its footprint and the rim
it shares with the apron, its weld — is hard at the plane's grade along
it (``pad_relief.pad_slope_pair_caps``, at most the pavement law's 5 %)
through the same per-pair lift as the 11-05a route; every other pair
keeps the apron cap.

Lattice / membrane (``emit.chords.apron_interior_spacing_m``): the M1 map
has no interior vertices (M0 open question 3); the membrane family is
therefore vacuous on v2's own publication — recorded in the M2 report,
nothing minted here.
"""
from __future__ import annotations

import typing as _t

from ..law import Law
from ..law.tables import is_rigid_role, role_cap, role_preferred_cap, snap_margin_m
from ..model.airport import Airport
from ..model.constraints import Diff, Row, Source
from ..model.frame import rotated_rectangle
from ..model.planar import PlanarMap, is_osm_ribbon_ref
from .apron_axis import axis_cap
from .pad_relief import pad_slope_pair_caps
from .geometry import (chord_midpoints_hit, chords_covered, face_cover,
                       chains_within, principal_axis)
from .helipad_apron import is_helicopter_record
from .precedence import View, view
from .taxi_route_yield import route_pair_caps

__all__ = ["apron_within_shape", "apron_edge_portions", "shared_apron_runs",
           "face_width", "STATS", "PREFERENCE_GROUP", "PREFERENCE_RULING",
           "YIELDED_PREFERENCE_RULING", "tiered_rows"]

#: The preference rows' escalation-group prefix (``Weights.preference``
#: key; ``solve/assemble.preference_weight``): ``apron:<face>:<k>``.
PREFERENCE_GROUP = "apron"
#: The preference row's citation: it states the apron law's PREFERRED
#: tier (``solve.relax.stated_role`` reads the ``common.roles.apron``
#: prefix; the row is never admitted to the relaxation — it is soft).
PREFERENCE_RULING = "common.roles.apron preferred tier (2026-09-06w)"
#: The same tier on a pair whose apron YIELDED with its runway (owner
#: RULINGS 2026-10-10j): a head of its own, so the solve can price it
#: under the taxi caps (``[design] yielded_preference_rulings``).
YIELDED_PREFERENCE_RULING = ("common.roles.apron preferred tier under a "
                             "yielded cap (2026-09-06w / 2026-10-10j)")

#: The last run's generator statistics by generator function name
#: (``generate`` publishes them as ``<generator>.<stat>``):
#: ``chords_outside_face`` — chords dropped for leaving their face (05ae-1).
STATS: dict[str, dict[str, int]] = {}

GEN = "apron"
#: The edge-portion rows' generator: they bind a NON-apron face's rim
#: and belong to that face's tier (the vertex rule), so they carry their
#: own name — a demotion of the apron tier never reads them as apron rows.
GEN_EDGE = "apron_edge_portion"


class _Tier:
    """One face's row minter: the hard row at ``hard`` and, where the
    law states a preference, the preference row on the same pair in its
    own group ``apron:<face>:<k>``."""

    def __init__(self, fid: int, ref: str, hard: float | None, preferred: float | None,
                 generator: str = GEN, ruling: str = PREFERENCE_RULING,
                 lift: _t.Mapping[tuple[int, int], float] | None = None,
                 axis: tuple[float, float, float, float] | None = None,
                 xy: _t.Mapping[int, tuple[float, float]] | None = None) -> None:
        self.fid, self.hard, self.preferred = fid, hard, preferred
        #: 11-05a (owner 2026-11-05 13:02Z): a pair on a yielded taxi
        #: route's path through the apron takes the route's cap
        #: (``taxi_route_yield.route_pair_caps``); every other pair keeps
        #: the face's
        self.lift = lift or {}
        #: 2026-12-01h (1): a face beside a yielded code-1 runway on
        #: credible lidar prices its hard pairs on that runway's axes
        #: (``apron_axis.axis_cap``; ``xy`` the vertices' plan positions)
        self.axis, self.xy = axis, xy
        self.k = 0
        self.generator = generator
        self.ruling = ruling        # the preference row's citation

    def rows(self, a: int, b: int, d: float, src: Source) -> tuple[Row, ...]:
        """The hard row (none when ``hard`` is ``None``: the face's own cap
        already holds it, an edge portion of a taxi face) and the
        preference row on the same pair, citing the hard row's inputs."""
        return self.mint(self.reserve(a, b, d, src))

    def rows_at(self, a: int, b: int, d: float, src: Source,
                hard: float | None, ruling: str) -> tuple[Row, ...]:
        """:meth:`rows` for ONE pair under another hard cap and preference
        citation — the group index stays this face's own sequence."""
        keep = self.hard, self.ruling
        self.hard, self.ruling = hard, ruling
        try:
            return self.rows(a, b, d, src) if self.n_rows else ()
        finally:
            self.hard, self.ruling = keep

    #: how many rows one pair mints — the hard row and / or the preference
    #: row, so a caller that DEFERS the minting can still count them
    @property
    def n_rows(self) -> int:
        return (self.hard is not None) + (self.preferred is not None)

    def reserve(self, a: int, b: int, d: float, src: Source
                ) -> tuple[int, int, float, Source, int]:
        """The pair with its PREFERENCE-GROUP INDEX taken, no ``Row`` built.

        The group name ``apron:<face>:<k>`` is assigned in the order the
        pairs are enumerated — including the pairs the face cover later
        rejects, which consume a ``k`` and mint nothing.  A caller that
        defers the minting to after the cover test must therefore take
        ``k`` HERE, in enumeration order, or every surviving group would
        be renamed (RULINGS 2026-09-14q, lane ``v2cost2``: OTHH built
        1.67 M rows to discard 1.44 M)."""
        k = self.k
        if self.preferred is not None:
            self.k += 1
        return (a, b, d, src, k)

    def mint(self, item: tuple[int, int, float, Source, int]) -> tuple[Row, ...]:
        """The rows of a pair :meth:`reserve` already indexed."""
        a, b, d, src, k = item
        out: list[Row] = []
        if self.hard is not None:
            hard = max(self.hard, self.lift.get((a, b) if a < b else (b, a), 0.0))
            if self.axis is not None and self.xy is not None:
                (xa, ya), (xb, yb) = self.xy[a], self.xy[b]
                hard = max(hard, axis_cap(self.hard, self.axis, xb - xa, yb - ya))
            out.append(Diff(a, b, hard, d, src))
        if self.preferred is not None:
            g = f"{PREFERENCE_GROUP}:{self.fid}:{k}"
            out.append(Diff(a, b, self.preferred, d,
                            Source(self.generator, self.ruling, src.inputs),
                            soft=g, ceiling=None))
        return tuple(out)


def tiered_rows(fid: int, ref: str, hard: float | None, preferred: float | None,
                generator: str = GEN) -> _Tier:
    """A face's tiered-row minter (module docstring)."""
    return _Tier(fid, ref, hard, preferred, generator)


def apron_within_shape(planar: PlanarMap, law: Law, airport: Airport
                       ) -> list[Row]:
    """Ring edges and spine chords HARD at the apron cap (1.5 %, 06w)
    with the 1 % preference row beside each; body chords within the body
    gate likewise (the 5 % back-edge class is not modelled — owed)."""
    vw = view(planar, law)
    lift = dict(route_pair_caps(planar))     # 11-05a: a yielded route's own pairs
    # 2026-11-19q (1): under a pad on an authored sloped plane, the pad's
    # own pairs (its footprint and the rim it shares with the apron) take
    # the plane's grade, up to the pavement law; nothing beyond the pad
    for k, g in pad_slope_pair_caps(planar, law, airport).items():
        lift[k] = max(g, lift.get(k, 0.0))
    cap = role_cap(law, "apron")
    if cap is None:
        return []
    pref = role_preferred_cap(law, "apron")
    pref_l = None if pref is None else pref.longitudinal
    fan = law.tables.common.apron_fan_ramp_max
    gate = law.tables.emit.within_shape.apron_body_chord_max_m
    min_d = law.tables.emit.identity.min_distinct_spacing_m
    rigid = {r for r in law.tables.precedence.roles if is_rigid_role(law, r)}
    strict = set(vw.spine)
    for fid, f in planar.faces.items():
        if f.role in rigid:
            strict.update(vw.rings[fid])
            for h in vw.holes[fid]:
                strict.update(h)
    # the census reads spine membership by PROXIMITY to the published axis
    # polylines (the weld tolerance): an apron vertex lying ON a taxi
    # centreline chord between two axis vertices is a spine node there
    # even when the noding left it off the breakline chain
    near = chains_within([[vw.xy[v] for v in ch] for bid, ch in vw.chains.items()
                          if planar.breaklines[bid].kind == "taxi_centerline"
                          and len(ch) >= 2], min_d)
    for f in vw.faces_of_role(("apron",)):
        for v in vw.rings[f.id]:
            if v not in strict and near(vw.xy[v]):
                strict.add(v)
    tol = snap_margin_m(law)
    rows: list[Row] = []
    outside = 0
    n_pref = 0
    n_cross = 0
    for f in vw.faces_of_role(("apron",)):
        # 2026-10-10j: a face tied to a yielded runway is hard at ITS cap
        # and its preference is the yielded head; every other face reads
        # the table, as before
        own = vw.caps[f.id][0] if vw.caps[f.id] is not None else cap.longitudinal
        # RULINGS 2026-11-29a: a HELICOPTER APRON's preference is its cap
        # (no 1 % row): within 2 % the ground governs
        rec = (getattr(planar, "taxi_caps", None) or {}).get(f.id)
        heli = is_helicopter_record(rec)
        tier = (_Tier(f.id, f.ref, own, None if heli else pref_l,
                      ruling=YIELDED_PREFERENCE_RULING, lift=lift,
                      axis=getattr(rec, "axis", None), xy=vw.xy)
                if own > cap.longitudinal
                else _Tier(f.id, f.ref, cap.longitudinal, pref_l, lift=lift))
        src_ring = Source(GEN, "common.roles.apron ring edge (2026-08-21b)",
                          (f"face:{f.id}", f.ref))
        src_spine = Source(GEN, "common.roles.apron frontage chord (2026-08-21c)",
                           (f"face:{f.id}", f.ref))
        src_body = Source(GEN, "apron body chord, strict (2026-08-24 amends 08-21c)",
                          (f"face:{f.id}", f.ref))
        src_long = Source(GEN, "apron body chord, stationed across the face "
                               "(2026-09-10t (2) amends 08-24)",
                          (f"face:{f.id}", f.ref))
        src_cross = Source(GEN, "common.roles.apron ring edge (2026-08-21b; "
                                "spec §62 (4): across the rings of one face)",
                           (f"face:{f.id}", f.ref))
        # THE CHORDS (never the ring edges) must stay inside the face (05ae-1)
        # THE CHORDS ARE RESERVED, NOT MINTED (RULINGS 2026-09-14q): the
        # face cover below rejects most of them, and a rejected pair's
        # ``Row`` objects were built only to be thrown away.
        chords: list[tuple[int, int, float, Source, int]] = []
        for ring in [vw.rings[f.id], *vw.holes[f.id]]:
            n = len(ring)
            for i in range(n):
                a = ring[i]
                a_strict = a in strict
                for j in range(i + 1, n):
                    b = ring[j]
                    d = vw.dist(a, b)
                    if d < min_d:
                        continue
                    adjacent = (j == i + 1) or (i == 0 and j == n - 1)
                    if adjacent:
                        rows.extend(tier.rows(a, b, d, src_ring))
                    elif a_strict or b in strict:
                        chords.append(tier.reserve(a, b, d, src_spine))
                    elif d <= gate + min_d:
                        # the body gate is read in the CENSUS'S OWN frame
                        # (equirectangular, ~0.2 % off this one at CYXY's
                        # latitude): inflated by the identity spacing, as
                        # the strip footprints are — measured CYXY way 88
                        # (lane v2fix288): a 60.10 m body chord here read
                        # 59.97 m there and was the one v2-verify row
                        # THE 5 % CLASS IS ONLY THE BACK-EDGE ZONES BETWEEN
                        # BUILDINGS (owner 2026-08-24, amends 08-21c): v2
                        # models no fan-ramp zone yet, so every body chord
                        # inside the gate holds the STRICT cap; ``fan`` is
                        # the back-edge zones' cap when M3b generates them
                        chords.append(tier.reserve(a, b, d, src_body))
                    else:
                        # THE GATE IS A CHORD LENGTH, NOT A COVERAGE LIMIT
                        # (owner RULINGS 2026-09-10t (2) / 10v (3)).  A pair
                        # past the gate used to get NO ROW AT ALL, so a path
                        # right across an apron body was unpriced: SPJC's
                        # terminal apron fell 4.66 m over 85.3 m — 5.46 %
                        # against a 1.5 % cap — between nodes -2440/-2477,
                        # which are 85 m apart and not ring-adjacent, and
                        # no apron grade row saw the path.  The rows are now
                        # STATIONED ACROSS THE FACE: the same apron cap over
                        # the pair's OWN distance, so every path across a
                        # body is priced.  The gate keeps its meaning as the
                        # longest chord priced in ONE row — a longer path is
                        # priced in ``ceil(d / gate)`` equal stations, which
                        # for a straight chord is exactly the same statement
                        # (cap x d) written per station, and never a weaker
                        # one.  The 05ae face cover below still applies: a
                        # chord leaving the pavement is still no path.
                        chords.append(tier.reserve(a, b, d, src_long))
        # A SHEET IS ONE BODY ACROSS ITS HOLES (spec §62 (4) R-E, issue #492;
        # owner RULINGS 2026-10-08c (4) / 09c / 09d (1): a pad takes the level
        # of the pavement it stands in, and the apron law holds across the
        # whole sheet).  The loop above pairs vertices of ONE ring, so a sheet
        # carrying its pads as holes had no within-shape row between a hole
        # rim and the next hole rim or the outer ring: every hole ring was
        # seated alone and two pads 6 m apart on one sheet stood 6-8 m apart
        # in level.  The pairs of two DIFFERENT rings inside the body gate
        # take the apron cap with its preference under the ring-edge head
        # (hard, and on the pair graph the pads' seats are read from), and
        # the face cover below rejects a chord through another hole.
        cyc = [vw.rings[f.id], *vw.holes[f.id]]
        for i, ring_a in enumerate(cyc):
            for ring_b in cyc[i + 1:]:
                for a in ring_a:
                    for b in ring_b:
                        d = vw.dist(a, b)
                        if min_d <= d <= gate + min_d:
                            chords.append(tier.reserve(a, b, d, src_cross))
                            n_cross += 1
        n_pref += tier.k
        if not chords:
            continue
        cover = face_cover(vw.face_ring_xy(f.id),
                           [[vw.xy[v] for v in h] for h in vw.holes[f.id]], tol)
        segs = [(vw.xy[c[0]], vw.xy[c[1]]) for c in chords]
        # the MIDPOINT screen first (one vectorised predicate, no
        # LineString built): a chord whose midpoint misses the cover is
        # not covered by it, so the full predicate runs on the survivors
        # only and the rejected pairs mint nothing
        hit = chord_midpoints_hit(cover, segs)
        live = [i for i in range(len(chords)) if hit[i]]
        inside = chords_covered(cover, [segs[i] for i in live])
        kept = set()
        for i, ok in zip(live, inside):
            if ok:
                kept.add(i)
        n_row = tier.n_rows
        for i, c in enumerate(chords):
            if i in kept:
                rows.extend(tier.mint(c))
            else:
                outside += 1
                n_pref -= n_row - 1
    STATS["apron_within_shape"] = {"chords_outside_face": outside,
                                   "preference_rows": n_pref,
                                   "cross_ring_pairs": n_cross}
    return rows


def face_width(xy: list[tuple[float, float]]) -> float:
    """The face's WIDTH: the short side of its minimum rotated rectangle
    (``shapely.minimum_rotated_rectangle``); a degenerate ring reads 0."""
    if len(xy) < 3:
        return 0.0
    from shapely.geometry import Polygon
    poly = Polygon(xy)
    if poly.area < 1e-6:                    # collinear / degenerate: no width
        return 0.0
    try:
        rect = rotated_rectangle(poly)
    except Exception:                       # a self-touching ring: fall back
        ax = principal_axis(xy)
        return 0.0 if ax is None else float(ax[2])
    pts = list(rect.exterior.coords)
    if len(pts) < 4:
        return 0.0
    import math as _m
    sides = [_m.hypot(pts[k + 1][0] - pts[k][0], pts[k + 1][1] - pts[k][1])
             for k in range(len(pts) - 1)]
    return float(min(s for s in sides if s > 0.0) if any(s > 0.0 for s in sides) else 0.0)


def shared_apron_runs(vw: View, fid: int, apron_v: frozenset[int],
                      ratio: float) -> list[list[int]]:
    """The LONG shared runs of face ``fid`` with the aprons: maximal
    contiguous ring runs whose every edge has both ends on an apron ring
    (the edge IS shared — same vertex ids in the planar map), kept when
    the run's length >= ``ratio`` × the face's width.  A closed run (the
    whole ring) is one run."""
    ring = vw.rings[fid]
    n = len(ring)
    if n < 2:
        return []
    width = face_width(vw.face_ring_xy(fid))
    shared_edge = [ring[i] in apron_v and ring[(i + 1) % n] in apron_v for i in range(n)]
    if all(shared_edge):
        total = sum(vw.dist(ring[i], ring[(i + 1) % n]) for i in range(n))
        return [list(ring)] if total >= ratio * width else []
    # rotate so the ring starts on a non-shared edge, then walk the runs
    start = next(i for i in range(n) if not shared_edge[i])
    runs: list[list[int]] = []
    cur: list[int] = []
    for k in range(1, n + 1):
        i = (start + k) % n
        if shared_edge[i]:
            if not cur:
                cur = [ring[i]]
            cur.append(ring[(i + 1) % n])
        elif cur:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    out: list[list[int]] = []
    for run in runs:
        length = sum(vw.dist(a, b) for a, b in zip(run, run[1:]))
        if length >= ratio * width:
            out.append(run)
    return out


def apron_edge_portions(planar: PlanarMap, law: Law, airport: Airport
                        ) -> list[Row]:
    """Every pair inside a LONG shared apron run of a governed non-apron,
    non-rigid face at the apron's cap (module docstring) — under the
    tiered law (06w) the HARD row only where the face's own cap is looser
    than the apron's hard cap (a road, a lot; a taxi face at 1.5 % already
    holds it), the PREFERENCE row wherever the face's cap is looser than
    the preference."""
    vw = view(planar, law)
    lift = route_pair_caps(planar)     # 11-05a: a yielded route's own pairs
    cap = role_cap(law, "apron")
    if cap is None:
        return []
    pref = role_preferred_cap(law, "apron")
    pref_l = None if pref is None else pref.longitudinal
    ratio = law.tables.emit.within_shape.apron_edge_portion_min_width_ratio
    min_d = law.tables.emit.identity.min_distinct_spacing_m
    apron_v: set[int] = set()
    for f in vw.faces_of_role(("apron",)):
        apron_v.update(vw.rings[f.id])
        for h in vw.holes[f.id]:
            apron_v.update(h)
    apron_fv = frozenset(apron_v)
    yielded = _portion_caps(vw, cap.longitudinal)
    rows: list[Row] = []
    for fid, f in planar.faces.items():
        if f.role == "apron" or vw.caps[fid] is None or is_rigid_role(law, f.role):
            continue
        # A MAPPED-ROAD RIBBON MINTS NO APRON ROW (RULINGS 2026-09-30aa rule
        # 1, owner 30z (1); issue #100 round 4, lane roadmint100e).  The
        # ribbon is WELDED to the apron rim one-way — it reads the apron's
        # values in stage 2 — so the shared run is the apron's own ring,
        # already priced by ``apron_within_shape``; 04t-2's all-pairs rows
        # along it are rows the airside did not have without the ribbon.
        # MEASURED (HECA replay vs sw1014): 16,040 such rows entered stage 1
        # by column on 238 ribbons.  Staging them to 2 instead (roadmint100b
        # tried, CYXY) leaves constant hard rows on fixed columns — no.
        if is_osm_ribbon_ref(f.ref):
            continue
        face_cap = vw.caps[fid][0]
        hard_here = cap.longitudinal if face_cap > cap.longitudinal else None
        pref_here = pref_l if pref_l is not None and face_cap > pref_l else None
        if hard_here is None and pref_here is None:
            continue                        # already at or under the apron's tiers
        runs = shared_apron_runs(vw, fid, apron_fv, ratio)
        if not runs:
            continue
        src = Source(GEN_EDGE, "common.roles.apron on the shared edge portion (04t-2)",
                     (f"face:{fid}", f.ref))
        tier = _Tier(fid, f.ref, hard_here, pref_here, GEN_EDGE, lift=lift)
        for run in runs:
            for i in range(len(run)):
                for j in range(i + 1, len(run)):
                    a, b = run[i], run[j]
                    d = vw.dist(a, b)
                    if d < min_d:
                        continue
                    along = yielded(a, b) if yielded is not None else None
                    if along is None:
                        rows.extend(tier.rows(a, b, d, src))
                        continue
                    # 2026-10-10j: the pair runs along an apron that
                    # YIELDED — hard at that apron's cap (where the face
                    # is looser still), its preference the yielded head.
                    # NOT on the runway's axes (2026-12-01h (1)): the pair
                    # is the taxi face's own rim, and the taxi family keeps
                    # its caps (MEASURED TFFJ: +25 census stub chords)
                    rows.extend(tier.rows_at(
                        a, b, d, src, along if face_cap > along else None,
                        YIELDED_PREFERENCE_RULING))
    return rows


def _portion_caps(vw: View, table: float):
    """``(a, b) -> the YIELDED cap of the apron the pair runs along``, or
    ``None`` for a pair along an apron at the table cap (owner RULINGS
    2026-10-10j) — and ``None`` instead of a function where no apron of
    the map yielded, so such a map takes the old path untouched.

    The apron a pair runs along is the one holding BOTH vertices; where
    several do, or none does (a run turning from one apron onto the
    next), the strictest of the aprons at either vertex — never a cap
    looser than an apron the pair touches."""
    caps = {f.id: vw.caps[f.id][0] for f in vw.faces_of_role(("apron",))
            if vw.caps[f.id] is not None}
    if not any(c > table for c in caps.values()):
        return None

    def at(v: int) -> set[int]:
        return {q for q in vw.vertex_faces.get(v, ()) if q in caps}

    def along(a: int, b: int) -> float | None:
        fa, fb = at(a), at(b)
        got = min((caps[q] for q in (fa & fb) or (fa | fb)), default=table)
        return got if got > table else None

    return along
