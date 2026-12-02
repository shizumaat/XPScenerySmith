"""THE TAXI CHAIN'S TARGET PROFILE — the ground's long-wave trend along
every taxi centreline (owner RULINGS 2026-09-10v (1); spec §8.6).

09b (2) ruled taxiways are DESIGNED LIKE RUNWAYS.  §8.2 (1) gave them the
runway's K pattern — a second difference along the centreline chain, RHS
0 — which is CURVATURE and has no level, so 10o measured CYXY's 1,664 m
parallel extrapolating its level from its far contact while the ground
rose under it, and 10t measured SPJC's `pav49` with the right MEAN and no
TILT.  Round 1's answer (one mean row per taxi BODY) was too coarse: a
taxi body is the whole connected taxi network (CYXY: ONE 853-vertex
body), and an airport-wide level cannot fix a local tilt (10v).

A runway gets its level from its threshold chord.  A taxiway has no
thresholds, so its level comes from the SAME place the runway's shape now
does (§21): the ground's LONG-WAVE TREND along its own chain — a moving
quadratic least-squares fit of the production DEM over
±`[design] runway_profile_window_m` (`constraints/trend.py`, the one
construction), TRICUBE-weighted.  Where the chain touches a RUNWAY the
contact is hard and flush (the runway is senior, its crown is the value),
so the trend is SHIFTED LINEARLY through those contacts exactly as §21
shifts through the threshold pins; a chain touching no runway takes the
fit unshifted.  A linear correction leaves the fit's second derivative
untouched, so a contact costs the profile no curvature.

The targets are published as ``PlanarMap.taxi_trend_z`` — a channel of
its own, never ``preferred_z``, because the two are priced differently:
``preferred_z`` is the runway's ``[design] chord`` (300) and the core's
road profile (``road``), while the taxi trend is WEAK
(``[design] taxi_trend``, below ``body_datum``).  The chain's own
second-difference rows (``taxi_profile``) stay: the trend says WHERE the
chain runs, the curvature row says HOW SMOOTHLY.

THE WHOLE FACE FOLLOWS THE TREND, NOT ONLY ITS SPINE (spec §8.6.1, round
3).  Round 2 priced the trend on the CENTRELINE row only, so the taxi
body's off-centreline vertices carried no binding at all (``why``:
"binding 0 — FREE") and where the ground rises ACROSS the body's width
the edge lagged: CYXY's parallel read −1.80 / −1.93 m against the DEM at
the 320 / 330 m stations of the owner's transect while its centreline sat
inside ±0.9 m.  Every vertex of a taxi-family face now carries the SAME
row family at the SAME weight, its target the chain's trend value at the
vertex's OWN STATION — the station of its FOOT on the nearest chain, so a
cross-section is handed one value and the transverse law (which owns the
crown and the cross-fall) is left to shape it.  The reach is
``[design] taxi_trend_face_reach_m``: a taxi-family vertex further than
that from every centreline is left free rather than pulled to a chain it
does not belong to.

THE GROUND ENTERS PAVEMENT ONLY THROUGH LONG-WAVE TRENDS (10v): this is a
window-length fit along a route, never a per-vertex DEM pull (08t (1)) —
the same statement §21.2 (5) makes for the runway.  Extending it across
the face changes NOTHING about that: the value handed to an edge vertex
is the same window-length fit, read at the same station.

THE TARGET IS HELD TO THE TAXI LAW (owner decision 2026-10-15g, issue
#742; ``constraints/taxi_trend_cap``): each chain's trend is clamped to its
longitudinal cap by the core's clamp, and the published targets are then
made to agree over the routes and with every runway contact's reach — so a
long valley can no longer pull a taxiway beyond its law.
"""
from __future__ import annotations

import dataclasses as _dc
import math as _math
import typing as _t

import numpy as np

from ..geom import exact
from .precedence import view
from .runway_chord import dem_degraded
from .taxi_trend_cap import (capped_chain, ceiled, held_by_contacts, low_hold_spans,
                             lowered_within_budget)
from ..geom.trend import shift_through, trend_of
from ..law import Law
from ..law.tables import is_value_role, role_cap
from ..model.airport import Airport
from ..model.planar import PlanarMap

__all__ = ["TaxiTrendReport", "taxi_trend_targets", "with_taxi_trend",
           "stage_one_retarget", "low_hold_retarget",
           "taxi_trend_block", "taxi_chains", "chain_of_face",
           "taxi_xsec_feet", "TAXI_CENTERLINE"]

#: The breakline kind whose chains ARE the taxi routes (the same kind
#: ``solve/design.py`` prices the second-difference profile along).
TAXI_CENTERLINE = "taxi_centerline"


class TaxiTrendReport(_t.TypedDict, total=False):
    """What the taxi trend fit covered."""

    chains: int               # centreline chains given a target profile
    chains_without: int       # chains with too few DEM samples (no target)
    vertices: int             # vertices carrying a trend target
    centerline_vertices: int  # of those, ON a centreline chain
    face_vertices: int        # of those, off-centreline taxi-face vertices
    face_out_of_reach: int    # taxi-face vertices past `taxi_trend_face_reach_m`
    face_reach_m: float
    max_foot_m: float         # the furthest foot actually used
    pins: int                 # runway contacts the trend was shifted through
    window_m: float
    max_above_dem_m: float    # the largest target − DEM (the fill it asks)
    max_below_dem_m: float    # the largest DEM − target (the cut)
    fallback: str             # why nothing was fitted, where nothing was
    xsec_vertices: int        # §61 feet published that carry no trend target
    xsec_pin_const: int       # of their chain ends, runway contacts (constants)
    xsec_far: int             # owned by a chain, foot past the face reach
    xsec_no_chain: int        # on taxi faces no chain owns
    capped_chains: int        # chains whose trend the cap clamp changed
    agreed: int               # targets moved to agree with their neighbours' reach
    held: int                 # targets clipped into the contacts' route reach
    held_worst_m: float       # the largest such clip
    held_worst_ll: list       # where it was
    contacts_contradicted: int  # targets whose contacts' reach is empty
    retarget_moved: int       # second pass: targets moved past the materiality
    retarget_worst_m: float   # second pass: the largest such move
    hold_passes: int          # passes the pair projection took
    hold_residual_m: float    # the worst pair excess it left
    hold_stalled: bool        # it stopped on no progress, not on settling
    short_connectors: list    # contact pairs too close to lose their height at the cap
    contacts: int             # runway (+ stage-1 apron) values the targets reach
    low_hold_spans: int       # pass 1b: chain spans ceiled between two low holds
    low_hold_moved: int       # of their targets, moved past the materiality
    low_hold_beyond: int      # of those, past a span (carried down within budget)
    low_hold_worst_m: float   # the largest such move
    low_hold_refused: int     # chains the window could not absorb whole (smoothed less)
    low_hold_calls: int       # the stage-1 solves the four above are summed over
    extra_contacts: int       # of those, the stage-1 apron levels
    by_chain: list            # [{"chain", "ll", "vertices", "pins", "length_m"}]


@_dc.dataclass(frozen=True)
class _Chain:
    """One taxi centreline chain in its own station frame."""

    bl: int
    vertices: tuple[int, ...]
    stations: tuple[float, ...]
    pins: tuple[int, ...]          # the chain's runway-contact vertices

    @property
    def length_m(self) -> float:
        return self.stations[-1] - self.stations[0] if self.stations else 0.0


def _chains(pm: PlanarMap, law: Law) -> list[_Chain]:
    """Every taxi centreline chain, its stations (cumulative plan distance
    from its first vertex) and its RUNWAY-CONTACT vertices — a chain vertex
    ringing a runway-family face, whose value the runway owns."""
    rwy = frozenset(law.tables.precedence.runway_family.members)
    out: list[_Chain] = []
    for bl in pm.breaklines.values():
        if bl.kind != TAXI_CENTERLINE:
            continue
        ch = bl.vertices(pm)
        if len(ch) < 2:
            continue
        st = [0.0]
        for a, b in zip(ch, ch[1:]):
            (ax, ay), (bx, by) = pm.vertices[a].xy, pm.vertices[b].xy
            st.append(st[-1] + exact.hypot(bx - ax, by - ay))
        pins = tuple(v for v in ch
                     if any(pm.faces[f].role in rwy
                            for f in pm.vertices[v].incident_faces))
        out.append(_Chain(bl.id, tuple(ch), tuple(st), pins))
    return out


def taxi_chains(pm: PlanarMap, law: Law) -> list[_Chain]:
    """EVERY TAXI CENTRELINE CHAIN in its own station frame — the public
    name of this module's one chain derivation (:func:`_chains`).

    Published because the EAT reach (``constraints/eat.py``, spec §36 (5))
    runs its ramp back along THE LOOP'S OWN CENTRELINE and must read the
    same chains, in the same station frame, that this module fitted the
    trend along: two derivations of "the loop's centreline" would withdraw
    a trend row on one frame and price it on another."""
    return _chains(pm, law)


def chain_of_face(pm: PlanarMap, law: Law,
                  chains: list[_Chain]) -> dict[int, int]:
    """face id -> the index in ``chains`` of THE CHAIN THAT SPEAKS FOR IT.

    The apt.dat centreline record (``taxi57``) and the pavement polygon
    (``pav28``) carry different refs, so the map's own incidence (I5) is
    the join.  A face belongs to the chain with the MOST of its vertices
    on it, ties to the longer chain: a chain merely crossing a junction
    fillet touches it at one or two vertices and never becomes its
    authority.  Measured: without this, CYXY's ``taxi_box`` short-pair
    rows go 6 -> 47 (the long parallel valuing a stub's far end at its own
    station gradient).

    ONE derivation, shared with the EAT reach (:func:`taxi_chains`)."""
    taxi = frozenset(law.tables.precedence.taxi_family.members)
    owner: dict[int, tuple[int, int, float]] = {}   # face -> (chain, hits, length)
    for i, c in enumerate(chains):
        hits: dict[int, int] = {}
        for v in c.vertices:
            for fid in pm.vertices[v].incident_faces:
                if pm.faces[fid].role in taxi:
                    hits[fid] = hits.get(fid, 0) + 1
        for fid, n in hits.items():
            cur = owner.get(fid)
            if cur is None or (n, c.length_m) > (cur[1], cur[2]):
                owner[fid] = (i, n, c.length_m)
    return {fid: i for fid, (i, _n, _l) in owner.items()}


def _faces_of_chain(pm: PlanarMap, law: Law,
                    chains: list[_Chain]) -> dict[int, list[int]]:
    """chain index -> the faces it speaks for (:func:`chain_of_face`,
    inverted)."""
    faces_of: dict[int, list[int]] = {}
    for fid, i in chain_of_face(pm, law, chains).items():
        faces_of.setdefault(i, []).append(fid)
    return faces_of


def _face_candidates(pm: PlanarMap, law: Law, fids: _t.Iterable[int],
                     have: _t.AbstractSet[int]) -> list[int]:
    """THE CANDIDATE WALK both face readings share (the trend's extension,
    §8.6.1, and the cross-section foot, §61): the vertices of ``fids``'
    rings and holes, in ring order, that are not in ``have`` and that the
    taxi family OWNS OUTRIGHT.

    A vertex the face SHARES with another VALUE surface — a runway contact
    (hard and flush, the runway's own value) or an apron edge (the apron
    body's plane, at ten times the trend's weight) — is no candidate: two
    authorities on one vertex is the `emit consensus mints violations`
    class.  A non-value role (the graded strip, a clearance) is not an
    authority and does not disqualify a vertex."""
    taxi = frozenset(law.tables.precedence.taxi_family.members)
    cand: list[int] = []
    seen: set[int] = set()
    for fid in fids:
        f = pm.faces[fid]
        vs = list(pm.ring_vertices(f.ring))
        for h in f.holes:
            vs += list(pm.ring_vertices(h))
        for v in vs:
            if v in have or v in seen:
                continue
            seen.add(v)
            if any(r not in taxi and is_value_role(law, r)
                   for r in pm.roles_at(v)):
                continue
            cand.append(v)
    return cand


def _feet(pm: PlanarMap, c: _Chain, cand: _t.Sequence[int]
          ) -> _t.Iterator[tuple[int, int, float, float]]:
    """``(v, j, t, d)`` per candidate: the FOOT of its perpendicular on
    chain ``c`` — the segment ``c.vertices[j] -> [j + 1]`` nearest to it,
    the parameter ``t`` in [0, 1] along that segment and the plan distance
    ``d`` in metres."""
    if not cand or len(c.vertices) < 2:
        return
    xy = [pm.vertices[v].xy for v in c.vertices]
    A = np.asarray(xy[:-1], dtype=float)
    D = np.asarray(xy[1:], dtype=float) - A
    LL = np.einsum("ij,ij->i", D, D)
    LL = np.where(LL > 0.0, LL, 1.0)
    P = np.asarray([pm.vertices[v].xy for v in cand], dtype=float)
    for lo in range(0, len(cand), 512):
        blk = P[lo:lo + 512]
        w = blk[:, None, :] - A[None, :, :]
        t = np.clip(np.einsum("nsj,sj->ns", w, D) / LL[None, :], 0.0, 1.0)
        rel = blk[:, None, :] - (A[None, :, :] + t[:, :, None] * D[None, :, :])
        d2 = np.einsum("nsj,nsj->ns", rel, rel)
        j = np.argmin(d2, axis=1)
        n = np.arange(len(blk))
        dist = np.sqrt(d2[n, j])
        for k, v in enumerate(cand[lo:lo + 512]):
            yield v, int(j[k]), float(t[k, j[k]]), float(dist[k])


def _face_extension(pm: PlanarMap, law: Law, chains: list[_Chain],
                    ats: list[_t.Callable[[float], float | None]],
                    have: _t.AbstractSet[int], reach_m: float,
                    window_m: float) -> tuple[dict[int, float], int, float]:
    """The trend extended from the chain to THE WHOLE TAXI FACE (module
    docstring): every vertex of a taxi-family face that carries no target
    yet takes the trend value at the station of its FOOT on that face's
    OWN centreline chain, within ``reach_m``.

    A CHAIN SPEAKS ONLY FOR THE FACES IT OWNS (the taxi-family faces most
    of whose chain vertices are its own), and only where it is LONG
    (its stations span at least half the fit window — the same test
    ``Trend.at`` puts on the fit's DEGREE).  Both bounds are MEASURED, not
    tidiness:

    * A FOREIGN chain projects the wrong direction.  Valuing a stub's face
      from the long parallel it meets spreads that parallel's own STATION
      gradient ACROSS the stub's width.  MEASURED at CYXY (v1 oracle / v2
      verify ``taxi_box`` short-pair rows, control 6 / 6): nearest long
      chain over every taxi vertex 22 / 36; every face the chain TOUCHES
      (a junction fillet counts) 34 / 47; the faces it OWNS 22 / 30.
    * A SHORT chain's trend is not a long-wave statement at all — it is a
      line through 100 m of ground — and sideways it asserts a level
      cross-section over ground it never sampled.  On the §8.6 stub fixture
      the 101 m junction stub's two side vertices, handed its own flat
      trend while the apron beside them leaned with the ground, pulled the
      junction 0.63 m down and bent the 1 km parallel 3.78x its own
      vertical-curve bound.

    So a stub, a cross connector and a junction fillet keep round 2's
    behaviour exactly (their centreline row, nothing across); a long
    taxiway's whole face follows its trend.  It is ONE value per vertex,
    the same the centreline gets at that station: the cross-section's
    shape stays the transverse law's, which is senior.

    Returns the new targets, how many candidates were out of reach, and the
    furthest foot distance actually used."""
    faces_of = _faces_of_chain(pm, law, chains)
    out: dict[int, float] = {}
    best: dict[int, float] = {}
    far = 0
    worst = 0.0
    for i, c in enumerate(chains):
        if len(c.vertices) < 2 or c.length_m < 0.5 * window_m:
            continue                     # only a LONG chain speaks across
        cand = _face_candidates(pm, law, faces_of.get(i, []), have)
        for v, j, t, d in _feet(pm, c, cand):
            if d > reach_m:
                far += 1
                continue
            if v in best and best[v] <= d:
                continue                 # a nearer chain of the same ref
            z = ats[i](c.stations[j] + t * (c.stations[j + 1] - c.stations[j]))
            if z is None:
                far += 1
                continue
            best[v] = d
            out[v] = float(z)
            worst = max(worst, d)
    return out, far, worst


def _landfall_pins(c: _Chain, tr, st_of: _t.Mapping[int, float],
                   landfall: _t.Mapping[int, float], grade: float) -> list[tuple[float, float]]:
    """The pins a deck over water's landfall gives the chain (#2156): the
    plate's top at its vertex and the trend itself where half the taxiway's
    own grade (``grade``) has brought it back -- the weld reaches no farther
    along the taxiway."""
    out = []
    for v in c.vertices:
        if v not in landfall or v in c.pins or grade <= 0.0:
            continue
        s = st_of[v]
        t0 = tr.at(s)
        if t0 is None:
            continue
        out.append((s, landfall[v]))
        run = abs(landfall[v] - t0) / (0.5 * grade)
        for q in (s - run, s + run):
            t = tr.at(q) if 0.0 < q < c.length_m else None
            if t is not None:
                out.append((q, float(t)))
    return out


def taxi_trend_targets(pm: PlanarMap, law: Law, airport: Airport,
                       report: TaxiTrendReport | None = None,
                       extra_contacts: _t.Mapping[int, float] | None = None
                       ) -> dict[int, float]:
    """Vertex id -> the TARGET PROFILE at its station (module docstring).

    A RUNWAY-CONTACT vertex is never given a target: the runway owns it,
    its contact stays hard and flush, and it serves here only as the pin
    the trend is shifted through."""
    window = float(law.tables.emit.design.runway_profile_window_m)
    reach = float(law.tables.emit.design.taxi_trend_face_reach_m)
    degraded = dem_degraded(airport)
    chains = _chains(pm, law)
    if report is not None:
        report.update(window_m=window, chains=0, chains_without=0, vertices=0,
                      centerline_vertices=0, face_vertices=0,
                      face_out_of_reach=0, face_reach_m=reach, max_foot_m=0.0,
                      pins=0, max_above_dem_m=0.0, max_below_dem_m=0.0,
                      by_chain=[])
    if degraded:
        if report is not None:
            report["fallback"] = degraded
            report["chains_without"] = len(chains)
        return {}
    out: dict[int, float] = {}
    above = below = 0.0
    by_chain: list[dict[str, _t.Any]] = []
    n_ok = n_no = n_pins = n_capped = 0
    fitted: list[_Chain] = []
    ats: list[_t.Callable[[float], float | None]] = []
    pinned_all: set[int] = set()
    caps_of = view(pm, law).caps
    # THE RUNWAY'S VALUES the targets must reach: every chain's runway
    # contacts (fitted or not — a short chain with no trend of its own
    # still has a contact the targets around it must reach), then every
    # runway vertex the runway profile valued (``preferred_z``): a taxi
    # face meets the runway along its whole mouth, not only where a
    # centreline crosses it (HECA: a stub's targets 31 m from its mouth
    # stood 4 m over the runway's value with only the chain pins held)
    contacts: dict[int, float] = {}
    for c in chains:
        for v in c.pins:
            z = pm.preferred_z.get(v, pm.vertices[v].dem_z)
            if z is not None:
                contacts.setdefault(v, float(z))
    rwy = frozenset(law.tables.precedence.runway_family.members)
    for v, z in pm.preferred_z.items():
        if v not in contacts and any(pm.faces[f].role in rwy
                                     for f in pm.vertices[v].incident_faces):
            contacts[v] = float(z)
    # a deck over water's landfall is a fixed level as a runway's is (#2156);
    # so is a stated pack deck's end line (#2363 R3): each station at the
    # anchor's level moved by its own top off the line's
    from .deck_anchor import station_level
    landfall = {v: station_level(a, v) for a in getattr(pm, "deck_anchors", ()) or ()
                if a.absolute for v in a.stations}
    contacts.update(landfall)
    weld_grade = min((float(cap.longitudinal) for cap in (
        role_cap(law, r) for r in sorted(law.tables.precedence.taxi_family.members))
        if cap is not None and cap.longitudinal), default=0.0)
    # the second pass's APRON LEVELS (RULINGS 2026-10-15i (3)): stage 1's
    # answer, JUNIOR to the runway's values (``held_by_contacts``)
    junior = {int(v): float(z) for v, z in (extra_contacts or {}).items()
              if int(v) not in contacts}
    # THE BRIDGE WINDOWS ARE BLIND (deck redesign PR B round 2; owner
    # 2026-11-03T21:16Z Q2: a deck's level is what the ROUTE GRAPH makes
    # feasible): the DEM inside a deck's ring or its cut reads the road
    # under it — KIAH's taxiway bridge obj24551 sank 1.8 m to it
    from .deck_anchor import blind, deck_holes
    inside = blind(deck_holes(pm))
    for c in chains:
        samples = [(s, float(pm.vertices[v].dem_z))
                   for v, s in zip(c.vertices, c.stations)
                   if pm.vertices[v].dem_z is not None and not inside(pm.vertices[v].xy)]
        tr = trend_of(samples, window)
        if tr is None:
            n_no += 1
            continue
        st_of = dict(zip(c.vertices, c.stations))
        pins = [(st_of[v], contacts[v]) for v in c.pins if v in contacts]
        pins += _landfall_pins(c, tr, st_of, landfall, weld_grade) if landfall else []
        raw = shift_through(tr, pins)
        at = capped_chain(raw, c, pm, law, caps_of)
        n_capped += at is not raw
        fitted.append(c)
        ats.append(at)
        pinned = set(c.pins) | (landfall.keys() & st_of.keys())
        pinned_all |= pinned
        n = 0
        for v, s in zip(c.vertices, c.stations):
            if v in pinned:
                continue
            t = at(s)
            if t is None:
                continue
            # a chain vertex shared by two chains keeps the FIRST target:
            # the chains agree to the fit's own precision and a vote here
            # would make the target depend on breakline id order
            out.setdefault(v, float(t))
            n += 1
        if n:
            n_ok += 1
            n_pins += len(pins)
            by_chain.append({"chain": c.bl,
                             "ll": [pm.vertices[c.vertices[0]].key[0],
                                    pm.vertices[c.vertices[0]].key[1]],
                             "vertices": n, "pins": len(pins),
                             "length_m": round(c.length_m, 1)})
        else:
            n_no += 1
    # THE WHOLE FACE, NOT ONLY ITS SPINE (round 3, module docstring): the
    # taxi body's off-centreline vertices take the SAME row at the SAME
    # weight, valued at their own station on the chain.
    n_center = len(out)
    face, far, foot = _face_extension(pm, law, fitted, ats,
                                      set(out) | pinned_all, reach, window)
    out.update(face)
    # THE TARGET IS HELD TO THE TAXI LAW across the network (owner
    # 2026-10-15g; ``constraints/taxi_trend_cap``): into the route reach of
    # every runway contact, so no target asks a grade the law forbids.
    out, held = held_by_contacts(pm, law, airport, out, contacts, junior)
    for v, t in out.items():
        dem = pm.vertices[v].dem_z
        if dem is not None:
            above = max(above, t - float(dem))
            below = max(below, float(dem) - t)
    if report is not None:
        report.update(capped_chains=n_capped, agreed=held["agreed"],
                      held=held["held"],
                      held_worst_m=held["worst_m"],
                      held_worst_ll=held["worst_ll"],
                      contacts_contradicted=held["contradicted"],
                      hold_passes=held["passes"],
                      hold_residual_m=held["residual_m"],
                      hold_stalled=held["stalled"],
                      short_connectors=held["short_connectors"],
                      contacts=len(contacts),
                      extra_contacts=len(junior))
        report.update(chains=n_ok, chains_without=n_no, vertices=len(out),
                      centerline_vertices=n_center, face_vertices=len(face),
                      face_out_of_reach=far, face_reach_m=reach,
                      max_foot_m=round(foot, 2),
                      pins=n_pins, max_above_dem_m=round(above, 3),
                      max_below_dem_m=round(below, 3),
                      by_chain=sorted(by_chain,
                                      key=lambda r: -r["length_m"])[:12])
    return out


def taxi_xsec_feet(pm: PlanarMap, law: Law,
                   report: TaxiTrendReport | None = None
                   ) -> dict[int, tuple[_t.Any, _t.Any, float]]:
    """THE TAXIWAY EDGE'S FOOT ON ITS OWN CENTRELINE (owner RULINGS
    2026-10-09e; spec §61 (1)): vertex -> ``(a, b, t)``.

    Every vertex of a taxi-family face that is not itself a centreline
    vertex and that the taxi family owns outright (:func:`_face_candidates`,
    the trend extension's own walk) takes the foot of its perpendicular on
    the chain :func:`chain_of_face` names for a face it rings — ANY length
    of chain, the nearest where two own faces it rings — within
    ``[design] taxi_trend_face_reach_m``.  §8.6.1 handed a face its chain's
    DEM trend only where the chain is long; this hands EVERY face its
    chain's SOLVED level, so no DEM enters (08t (1), 10v) and a short
    chain's edge is no longer named by nothing.

    An end that is a RUNWAY CONTACT of any chain is published as
    ``("pin", value)``, the value :func:`taxi_trend_targets` shifts the
    trend through (``preferred_z``, else the DEM): a constant in the row.

    A vertex that also carries a trend target is published too — the solve
    prices the foot only where no trend row exists, read at assembly time,
    so a trend withdrawn later (``constraints/eat``) leaves the edge on its
    centreline rather than on nothing (§61 (7) row 10)."""
    reach = float(law.tables.emit.design.taxi_trend_face_reach_m)
    taxi = frozenset(law.tables.precedence.taxi_family.members)
    chains = _chains(pm, law)
    on_chain: set[int] = set()
    pins: set[int] = set()
    for c in chains:
        on_chain.update(c.vertices)
        pins.update(c.pins)
    faces_of = _faces_of_chain(pm, law, chains)
    best: dict[int, tuple[float, int, int, float]] = {}
    for i, c in enumerate(chains):
        cand = _face_candidates(pm, law, faces_of.get(i, []), on_chain)
        for v, j, t, d in _feet(pm, c, cand):
            if v not in best or d < best[v][0]:
                best[v] = (d, i, j, t)
    out: dict[int, tuple[_t.Any, _t.Any, float]] = {}
    far = pin_const = 0
    for v, (d, i, j, t) in best.items():
        if d > reach:
            far += 1
            continue
        ends: list[_t.Any] = []
        for u in (chains[i].vertices[j], chains[i].vertices[j + 1]):
            if u in pins:
                z = pm.preferred_z.get(u, pm.vertices[u].dem_z)
                if z is None:
                    break                # a contact with no value names nothing
                ends.append(("pin", float(z)))
                pin_const += 1
            else:
                ends.append(int(u))
        else:
            out[v] = (ends[0], ends[1], float(t))
    if report is not None:
        owned = set(best)
        unowned = [fid for fid, f in pm.faces.items() if f.role in taxi]
        no_chain = [v for v in _face_candidates(pm, law, unowned, on_chain)
                    if v not in owned]
        report.update(
            xsec_vertices=sum(1 for v in out if v not in pm.taxi_trend_z),
            xsec_pin_const=pin_const, xsec_far=far,
            xsec_no_chain=len(no_chain))
    return out


def stage_one_retarget(pm: PlanarMap, law: Law, airport: Airport,
                       levels: _t.Mapping[int, float],
                       report: TaxiTrendReport | None = None
                       ) -> dict[int, float] | None:
    """THE SECOND PASS (owner RULINGS 2026-10-15i (3), option (b)): the
    taxi trend targets again, with the APRON LEVELS STAGE 1 SOLVED as
    contacts beside the runway's values (``taxi_trend_cap
    .stage_one_contacts``), so a taxiway meeting an apron its pads hold
    low starts its descent early enough to meet it within the cap.

    Restricted to the vertices ``pm`` already prices (a target the EAT
    reach withdrew stays withdrawn).  ``None`` when nothing moves by the
    elevation materiality — the first pass stands and nothing is
    re-solved."""
    from .taxi_trend_cap import stage_one_contacts
    have = pm.taxi_trend_z
    if not have:
        return None
    extra = stage_one_contacts(pm, law, levels)
    if not extra:
        return None
    rep: TaxiTrendReport = {} if report is None else report
    new = taxi_trend_targets(pm, law, airport, rep, extra_contacts=extra)
    out = {v: new.get(v, t) for v, t in have.items()}
    tol = float(law.tables.emit.materiality.elevation_m)
    moved = [abs(out[v] - t) for v, t in have.items()]
    rep["retarget_moved"] = sum(1 for d in moved if d > tol)
    rep["retarget_worst_m"] = round(max(moved, default=0.0), 3)
    return out if rep["retarget_moved"] else None


def low_hold_retarget(pm: PlanarMap, law: Law,
                      levels: _t.Mapping[int, float],
                      report: TaxiTrendReport | None = None
                      ) -> dict[int, float] | None:
    """BETWEEN TWO LOW HOLDS (issue #517; ``taxi_trend_cap`` hold (3)): the
    published targets of ``pm`` with every chain span between two LOW
    HOLDS (``taxi_trend_cap.low_hold_spans``: local minima of the held
    stage-1 ``levels`` — pass 1b, the hold rows in — along the chain, more
    than ``[cockpit] visual_m`` under their targets) CEILED at the line
    between the two held levels — the centreline's interior vertices at
    their own station, the faces a long chain speaks for (§8.6.1, the
    trend extension's own walk and reach) at their foot's, and the two
    holds at the level they are held at.  The trend is never shifted
    through a hold and nothing outside a span moves: the span alone stops
    bulging back up toward the ground between two entrances held low.
    ``None`` when nothing moves by the elevation materiality."""
    have = pm.taxi_trend_z
    if not have or not levels:
        return None
    margin = float(law.tables.emit.cockpit.visual_m)
    window = float(law.tables.emit.design.runway_profile_window_m)
    reach = float(law.tables.emit.design.taxi_trend_face_reach_m)
    chains = _chains(pm, law)
    on_chain = {v for c in chains for v in c.vertices}
    faces_of = _faces_of_chain(pm, law, chains)
    # a chain shorter than the no-step window holds no bulge of its own:
    # the law already prices its two ends as one pair (HECA, #517: 3-30 m
    # junction leaves "spanned" between holds 0.0-0.1 m apart)
    min_chain = float(law.tables.emit.no_step.window_m)
    new: dict[int, float] = {}
    groups: list[set[int]] = []          # one per chain: carried, or dropped, whole
    n_spans = 0
    for i, c in enumerate(chains):
        if c.length_m < min_chain:
            continue
        spans = low_hold_spans(c, levels, have, margin)
        if not spans:
            continue
        n_spans += len(spans)
        grp: set[int] = set()
        groups.append(grp)
        ends = {s for sp in spans for s in (sp[0], sp[2])}
        for v, s in zip(c.vertices, c.stations, strict=True):
            if v in have:
                z = float(levels[v]) if s in ends else ceiled(spans, s, have[v])
                new[v] = min(new.get(v, have[v]), z)
                grp.add(v)
        if c.length_m < 0.5 * window:
            continue                     # only a LONG chain speaks across
        cand = [v for v in _face_candidates(pm, law, faces_of.get(i, []), on_chain)
                if v in have]
        for v, j, t, d in _feet(pm, c, cand):
            if d <= reach:
                s = c.stations[j] + t * (c.stations[j + 1] - c.stations[j])
                new[v] = min(new.get(v, have[v]), ceiled(spans, s, have[v]))
                grp.add(v)
    tol = float(law.tables.emit.materiality.elevation_m)
    # the targets past a span carried down within budget of it, so the
    # ceiling is never a step the solve trades against the caps; a chain
    # whose ceiling the law's window cannot absorb is smoothed less
    refused: list[int] = []
    out = (lowered_within_budget(pm, law, have, new, groups, refused,
                                 floor={v: min(float(have[v]), float(z))
                                        for v, z in levels.items() if v in have})
           if new else dict(have))
    moved = [have[v] - z for v, z in out.items()]
    # called once per later stage-1 solve: the report SUMS the calls (the
    # last call alone read "1 span, worst 0.59 m" at HECA while the first
    # had moved 1628 targets that stood for every later solve)
    rep: TaxiTrendReport = {} if report is None else report
    n_moved = sum(1 for d in moved if d > tol)
    rep["low_hold_calls"] = rep.get("low_hold_calls", 0) + 1
    rep["low_hold_spans"] = rep.get("low_hold_spans", 0) + n_spans
    rep["low_hold_refused"] = rep.get("low_hold_refused", 0) + len(refused)
    rep["low_hold_moved"] = rep.get("low_hold_moved", 0) + n_moved
    rep["low_hold_beyond"] = rep.get("low_hold_beyond", 0) + sum(
        1 for v, z in out.items() if v not in new and have[v] - z > tol)
    rep["low_hold_worst_m"] = max(rep.get("low_hold_worst_m", 0.0),
                                  round(max(moved, default=0.0), 3))
    if not n_moved:
        return None
    return out


def with_taxi_trend(pm: PlanarMap, law: Law, airport: Airport,
                    report: TaxiTrendReport | None = None) -> PlanarMap:
    """``pm`` with the taxi chains' target profiles published in
    ``taxi_trend_z`` (its own channel — see the module docstring) and the
    taxiway edges' feet on their centrelines in ``taxi_xsec`` (spec §61)."""
    targets = taxi_trend_targets(pm, law, airport, report)
    if targets:
        pm = _dc.replace(pm, taxi_trend_z=dict(targets))
    feet = taxi_xsec_feet(pm, law, report)
    if not feet:
        return pm
    return _dc.replace(pm, taxi_xsec=feet)


def taxi_trend_block(pm: PlanarMap, law: Law,
                     z: _t.Sequence[float]) -> dict[str, _t.Any]:
    """THE REPORT the round owes (RULINGS 2026-09-10v): per taxi chain its
    TREND RESIDUAL — the built surface against the published target along
    that chain (RMS and max), and the chain's own |z − DEM|.  Read after
    the solve and the projection, from the SAME channel the rows were
    priced from, so the number is the residual of the row that exists."""
    tt = pm.taxi_trend_z
    if not tt:
        return {}
    chains = _chains(pm, law)
    rows: list[dict[str, _t.Any]] = []
    worst = 0.0
    for c in chains:
        d2 = []
        dem2 = []
        for v in c.vertices:
            t = tt.get(v)
            if t is None:
                continue
            d2.append(float(z[v]) - float(t))
            dem = pm.vertices[v].dem_z
            if dem is not None:
                dem2.append(float(z[v]) - float(dem))
        if not d2:
            continue
        rms = _math.sqrt(sum(x * x for x in d2) / len(d2))
        mx = max(abs(x) for x in d2)
        worst = max(worst, mx)
        rows.append({"chain": c.bl,
                     "ll": [pm.vertices[c.vertices[0]].key[0],
                            pm.vertices[c.vertices[0]].key[1]],
                     "length_m": round(c.length_m, 1),
                     "vertices": len(d2), "pins": len(c.pins),
                     "rms_m": round(rms, 3), "max_m": round(mx, 3),
                     "mean_off_dem_m": round(sum(dem2) / len(dem2), 3)
                     if dem2 else None})
    rows.sort(key=lambda r: -r["max_m"])
    return {"chains": len(rows), "vertices": len(tt),
            "worst_residual_m": round(worst, 3),
            "rms_m": round(_math.sqrt(sum(exact.sq(r["rms_m"]) * r["vertices"]
                                          for r in rows)
                                      / max(1, sum(r["vertices"] for r in rows))), 3),
            "by_chain": rows[:12]}
