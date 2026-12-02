"""§27 AN AIRSIDE EDGE MAKES A LOT AIRSIDE — the airside-edge law
(owner RULINGS 2026-09-12c, extended by 2026-09-12f; Fable 2026-09-12e).

Owner 12c: "shapeID 81 at 40.461514, -3.5732897 cannot be groundside
because it shares a long edge with an apron.  Something can only be
groundside if it has no connection to airside other than a service
road."  Owner 12f: roads flip too, and the exemption is a MOUTH.

THE ONE DERIVATION SITE (08-30l).  ``roles.classify`` calls
``airside_edge_flip`` ONCE, after every groundside verdict is in (the
`lot` / `strip` source branch, the 11ac demotion, the 04u open default,
the corridor roads outside the pavement union), so the rule is spelled
here and nowhere else and ``side`` stays a pure function of ``role``
(``law.tables.role_side``): no downstream consumer changes.

It lives apart from ``roles.py`` only because that file is at its
1000-line ceiling (``tests/auto_patch_v2/test_model.py``).
"""
from __future__ import annotations

import math
import typing as _t

import numpy as _np
from shapely.geometry import LineString, Polygon
from shapely.ops import nearest_points, unary_union
from shapely.strtree import STRtree

from ..geom.valid_area import valid_area
from ..law import Law
from ..law.tables import role_side
from ..model.frame import rectangle_axes
from .reachability import ACCESS_KEY, Access, cell_pieces, smallest_half_width, split_by_reach
from .rules import Rules

__all__ = ["airside_edge_flip", "mapped_car_park", "EDGE_CANDIDATES"]


#: §27 (owner RULINGS 2026-09-12c, Fable 12e): a face this thin — area
#: over perimeter, the radius of its inscribed circle — is an EMIT
#: ARTEFACT (a weld sliver, a ring shaved off a page), not a surface
#: anyone parks on or drives; it never flips, whatever it touches.
#: Measured at LEMD: 34 such slivers (`dsf:pol255#2` and friends,
#: 20-200 m2 on a 200-800 m perimeter) share 100+ m with airside pavement
#: each.
_LOT_SLIVER_RADIUS_M = 1.0

#: §27 (5) (owner RULINGS 2026-09-12f): a contact is END-ON — a MOUTH —
#: only when it runs across the strip rather than along it.  Within this
#: many degrees of the strip axis' NORMAL is transverse.
_MOUTH_TRANSVERSE_DEG = 45.0

#: §27 (1) + (5) + (6): the groundside roles the airside-edge rule judges.
#: The owner's 12c sentence is UNIVERSAL — "something can only be
#: groundside if it has no connection to airside other than a service
#: road" — so every groundside PAVEMENT role is judged: the LOT class,
#: the FREE ROADS (12f (a), the free-road ruling 2026-07-27) and the OPEN
#: PAGE (12i).  04u's "open pavement is never apron BY DEFAULT" holds
#: where no airside edge exists; a >= `airside_edge_min_m` lateral airside
#: edge IS evidence, and a default yields to evidence.  The groundside
#: STRUCTURE ramps (`tunnel_ramp`, `door_ramp`, `garage_ramp`,
#: `wall_corridor_ramp`) are NOT pavement anyone drives an aircraft on and
#: are never candidates.
EDGE_CANDIDATES = (
    "parking_lot", "service_road", "service_junction", "groundside_pavement")

#: #2134: the mark of a face §27 made TAXI FAMILY (its host was no apron)
_TAXI_HOST_KEY = "airside_edge_taxi_host"

#: The FREE ROADS: the only faces that offer a MOUTH (§27 (5)).
_ROAD_ROLES = ("service_road", "service_junction")


def _road_neck(evid: dict) -> bool:
    """#1900 (owner RULINGS 2026-11-10l, HECA ``dsf:objpav99``): a
    corridor's road-wide NECK outside its route territory, no taxi
    centreline on it and a mapped road beside it (``neck.road_arms``,
    ``roles.classify``'s arm-road verdict), is a SERVICE ROAD and "§27
    must not flip it to apron" — the taxiway it leaves at both mouths and
    the pack strip along it are not an apron it sits against.  The same
    holds for an ARM a mapped road runs beside (``neck_road_beside``,
    RULINGS 2026-11-11e (1a): HECA's crossing leg east of taxiway G)."""
    return bool(evid.get("arm_road") and evid.get("corridor_road_arm")
                and (evid.get("neck_kind") == "neck" or evid.get("neck_road_beside")))


def mapped_car_park(evid: dict, rules: Rules) -> bool:
    """RULINGS 2026-11-13s (1) (#1338, #1854): a face whose verdict is LOT
    by OSM car-park cover (``amenity=parking`` over at least ``[lot]
    parking_cover_fraction`` of its source page) is a surveyed car park —
    an airside edge does not make it apron (12c's own case, LEMD shape 81,
    carries no ``amenity=parking``)."""
    return evid.get("source_class") == "lot" and \
        float(evid.get("source_parking_cover", 0.0)) >= float(rules.lot.parking_cover_fraction)


def _flank_car_park(evid: dict, rules: Rules) -> bool:
    """Owner 2026-11-16T14:18Z (#2099 G2, CYYZ ``dsf:pol88`` /
    ``dsf:pol89``: "a parking lot for vehicles ... even though a taxiway
    runs along two sides"): a face whose verdict is LOT (a mapped road
    inside or reaching it, no taxi centreline, no startup, no mapped apron)
    and that carries MAPPED car-park cover at the noise floor
    (``[lot] flank_car_park_cover``, the same floor ``apron_cover_fraction``
    is for apron: OSM never draws ``amenity=parking`` over an apron) is a
    car park.  A TAXIWAY'S FLANK does not make it apron — only an apron
    edge does (12c's own words: "shares a long edge with an apron");
    ``airside_edge_flip`` reads its contact with the taxi family apart."""
    return evid.get("source_class") == "lot" and \
        float(evid.get("source_parking_cover", 0.0)) >= float(rules.lot.flank_car_park_cover)


def _strip_axis_width(poly: Polygon,
                      cache: dict | None = None) -> tuple[tuple[float, float], float]:
    """``(unit axis, width)`` of ``poly`` read as a STRIP: the long side
    direction and the short side length of its minimum rotated
    rectangle.  Degenerate rings give ``((1, 0), 0.0)``."""
    if cache is not None and id(poly) in cache:
        return cache[id(poly)]
    # ONE spelling of the rectangle reading (``model.frame.rectangle_axes``;
    # issue #110 reads the SAME long/short sides for the road-ribbon
    # proportions).  It carries ``rotated_rectangle``'s warning guard, so
    # GEOS' oriented_envelope no longer trips numpy's error state on an
    # axis-aligned box — a warning, never a wrong answer.
    axis, _long_m, short_m = rectangle_axes(poly)
    out = (axis, short_m)
    if cache is not None:
        cache[id(poly)] = out
    return out


def _chord_dir(geom) -> tuple[float, float] | None:
    """Unit direction of a contact: the longest chord of its vertices —
    the cap's own line for an end-on contact, the run for a lateral one."""
    pts: list[tuple[float, float]] = []
    for g in getattr(geom, "geoms", [geom]):
        pts.extend(getattr(g, "coords", []))
    if len(pts) < 2:
        return None
    best = None
    bd = -1.0
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            d = (pts[i][0] - pts[j][0]) ** 2 + (pts[i][1] - pts[j][1]) ** 2
            if d > bd:
                bd, best = d, (pts[i], pts[j])
    if best is None or bd <= 0.0:
        return None
    (ax, ay), (bx, by) = best
    n = math.hypot(bx - ax, by - ay) or 1.0
    return ((bx - ax) / n, (by - ay) / n)


class _Roads:
    """The free-road CENTRELINES (the 1206 truck chains) a §27 contact
    may be the mouth of, with the station geometry that reads a neck."""

    __slots__ = ("lines", "tree", "weld_m", "max_w", "run_m")

    def __init__(self, lines, weld_m: float, max_w: float, run_m: float):
        self.lines = [ln for ln in lines if ln is not None and not ln.is_empty
                      and ln.length > 0.0]
        self.tree = STRtree(self.lines) if self.lines else None
        self.weld_m = float(weld_m)
        self.max_w = float(max_w)
        self.run_m = float(run_m)


def _cross_section(face: Polygon, line: LineString, s: float,
                   half: float) -> float:
    """Length of ``face`` cut across ``line`` at station ``s`` — the piece
    of the normal segment (half-length ``half``) that holds the station."""
    p = line.interpolate(s)
    q = line.interpolate(min(line.length, s + 0.5))
    r = line.interpolate(max(0.0, s - 0.5))
    dx, dy = q.x - r.x, q.y - r.y
    n = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / n * half, dx / n * half
    xs = LineString([(p.x - nx, p.y - ny), (p.x + nx, p.y + ny)]
                    ).intersection(face)
    piece = 0.0
    for g in getattr(xs, "geoms", [xs]):
        if g.geom_type == "LineString" and g.distance(p) < 0.6:
            piece = max(piece, g.length)
    return piece


def _centreline_mouth(face: Polygon, contact, factor: float,
                      roads: _Roads) -> bool:
    """§27 (5), the CENTRELINE mouth (issue #2, CYXY-1): a contact is also
    a mouth when a free-road centreline ENTERS ``face`` through it — the
    road whose own strip was differenced into the lot page by design
    (``roles._cut_lines``: a free route part inside a strip/lot does not
    cut again), so neither face in contact is a born road.

    The chain passes within ``weld_m`` of the contact and runs on into the
    face; the face's cross-section across the chain, read at stations
    ``weld_m .. service.min_run_m`` in, has a median at most
    ``service.free_max_width_m`` (a road NECK, not a lot the road merely
    crosses); the contact is transverse to the chain (within
    ``_MOUTH_TRANSVERSE_DEG`` of its normal, the face rule); and the
    contact's extent along the chain's NORMAL is at most ``factor`` necks.
    Measured at CYXY `dsf:pol123` / route50: 8.9 m <= 1.5 x 7.1 m."""
    if roads is None or roads.tree is None:
        return False
    weld = roads.weld_m
    for j in roads.tree.query(contact.buffer(weld), predicate="intersects"):
        line = roads.lines[int(j)]
        s0 = line.project(nearest_points(line, contact)[0])
        best: tuple[int, list[float]] | None = None
        for sign in (1, -1):
            widths: list[float] = []
            d = max(weld, 1.0)
            while d <= roads.run_m + 1e-9:
                s = s0 + sign * d
                if s < 0.0 or s > line.length:
                    break
                if face.distance(line.interpolate(s)) > 0.1:
                    break
                widths.append(_cross_section(face, line, s, roads.max_w))
                d += 1.0
            if len(widths) >= 2 and (best is None or len(widths) > len(best[1])):
                best = (sign, widths)
        if best is None:
            continue
        sign, widths = best
        neck = float(_np.median(widths))
        if neck <= 0.0 or neck > roads.max_w:
            continue
        a = line.interpolate(s0)
        b = line.interpolate(min(line.length, max(0.0, s0 + sign * roads.run_m)))
        ax, ay = b.x - a.x, b.y - a.y
        n = math.hypot(ax, ay)
        if n <= 0.0:
            continue
        axis = (ax / n, ay / n)
        cd = _chord_dir(contact)
        if cd is not None and abs(cd[0] * axis[0] + cd[1] * axis[1]) >= \
                math.cos(math.radians(90.0 - _MOUTH_TRANSVERSE_DEG)):
            continue
        nrm = (-axis[1], axis[0])
        proj = [x * nrm[0] + y * nrm[1]
                for g in getattr(contact, "geoms", [contact])
                for x, y in getattr(g, "coords", [])]
        if proj and max(proj) - min(proj) <= factor * neck:
            return True
    return False


def _is_mouth(face: Polygon, other: Polygon, contact, factor: float,
              face_is_road: bool, other_is_road: bool,
              cache: dict | None = None, roads: _Roads | None = None) -> bool:
    """§27 (5): is this contact a FREE ROAD's END CAP — its mouth?

    The owner's exemption is a road meeting the shape END-ON: "a
    groundside shape stays groundside only when every airside contact it
    has is a free road meeting it end-on at the road's mouth".  So the
    STRIP is the ROAD of the pair — by its ORIGINAL role, since a road
    that flipped to apron still offers its mouth to the shape beyond it —
    and where NEITHER face is a road there is no mouth at all: a lot
    meeting an apron is a lateral contact however short.  A mouth is at
    most ``factor`` strip-widths long AND transverse to the road's axis.
    A contact a free-road CENTRELINE enters the face through is a mouth
    too (``_centreline_mouth``, issue #2): the road's strip may live
    inside the lot page, where no face is a born road.
    """
    if face_is_road and other_is_road:
        ax_f, w_f = _strip_axis_width(face, cache)
        ax_o, w_o = _strip_axis_width(other, cache)
        axis, width = (ax_f, w_f) if w_f <= w_o else (ax_o, w_o)
    elif face_is_road:
        axis, width = _strip_axis_width(face, cache)
    elif other_is_road:
        axis, width = _strip_axis_width(other, cache)
    else:
        return _centreline_mouth(face, contact, factor, roads)
    if width > 0.0 and contact.length <= factor * width:
        d = _chord_dir(contact)
        if d is None:
            return True                              # a point touch is no edge
        cos = abs(d[0] * axis[0] + d[1] * axis[1])
        if cos < math.cos(math.radians(90.0 - _MOUTH_TRANSVERSE_DEG)):
            return True
    return _centreline_mouth(face, contact, factor, roads)


def _weld_band(face: Polygon, weld_m: float):
    """The band ``weld_m`` either side of ``face``'s boundary, VALID.  A
    cell carries the planar grid's precision model, and a buffer made from
    it inherits the model: GEOS rounds the offset arcs onto the grid, and
    where two arcs meet within a cell the band's ring self-crosses —
    MEASURED #1198 KBLI: a 21,019.8 m2 airside cell's 1 m band
    self-crossed at (384.225, -298.143) and the contact intersection
    raised ``side location conflict``.  The band is made from the cell's
    floating valid area (``geom.valid_area``: the coordinates lie where
    they lie), so the buffer is exact; repairing the rounded band instead
    fills its hole (8,763 m2 for 3,556 m2) and is refused."""
    return valid_area(face).boundary.buffer(weld_m)


def _lateral_airside_m(face: Polygon, face_is_road: bool, tree: STRtree,
                       air: list[tuple[Polygon, bool]], weld_m: float,
                       factor: float, cache: dict | None = None,
                       roads: _Roads | None = None, storey=None,
                       across: list | None = None, fences=None) -> float:
    """Metres of ``face``'s boundary running LATERALLY along airside
    pavement, measured WELD-TOLERANT at ``emit.identity.weld_spacing_m``.

    The classification cells are PRE-WELD: two cells the planar pass will
    weld into one shared edge are up to ``weld_m`` apart here, so exact
    boundary coincidence under-reads the edge the owner sees in the
    emitted patch by ~30 % (LEMD `pav137` / shapeID 81: 95.0 m exact,
    140.2 m welded).  So each airside boundary is buffered by the weld
    spacing and the face's boundary is measured INSIDE that band.  MOUTH
    contacts (§27 (5)) are dropped; the remainder is UNIONED, so two
    airside faces claiming the same run of boundary count it once.

    A contact ACROSS A UNIT'S OWN STOREY is no apron contact (owner answer
    47, 2026-10-20, #1099): the run of it inside ``storey`` — the plan
    footprints of pack parts authored a storey above their unit's airside
    floor (``airport.unit_storey``), widened by the weld — is dropped, and
    appended to ``across`` when one is handed in.

    A contact a FENCE RUNS ALONG is no apron contact either (owner RULINGS
    2026-11-13s (2): "never airside on both sides of a fence"): its run
    ``fences.along`` reads (``fence_division._FenceBand``) is dropped.
    """
    lateral = []
    for j in tree.query(face.buffer(weld_m), predicate="intersects"):
        other, other_is_road = air[int(j)]
        contact = face.boundary.intersection(_weld_band(other, weld_m))
        if contact.is_empty or contact.length <= 0.0:
            continue
        if _is_mouth(face, other, contact, factor, face_is_road,
                     other_is_road, cache, roads):
            continue
        run = fences.along(contact) if fences is not None else None
        if run is not None:
            contact = contact.difference(run.buffer(1e-6))
            if contact.is_empty:
                continue
        if storey is not None:
            if across is not None:
                across.append(contact.intersection(storey))
            contact = contact.difference(storey)
            if contact.is_empty:
                continue
        lateral.append(contact)
    if not lateral:
        return 0.0
    return float(unary_union(lateral).length)


def _keep_across(final: list[list], i: int, run, storey, cuts, to_xy,
                 h: float | None = None) -> None:
    """Record on ``final[i]`` that §27 kept it groundside across a storey
    (``classify.storey_edge``), and hand its run to ``cuts``; ``h``, when
    given, is the storey's rise already read."""
    from . import storey_edge as _se
    if h is None and to_xy is not None:
        h = _se.storey_height(storey, run, to_xy)
    ev = dict(final[i][4], **{_se.STOREY_M_KEY: round(float(run.length), 1)})
    if h is not None:
        # #1905: an upper floor over lower ground is no level of the lot
        ok = _se.ground_confirms(storey, final[i][2], run, h)
        ev[_se.STOREY_Y_KEY if ok is not False else _se.STOREY_UNCONFIRMED_KEY] = h
    final[i][4] = ev
    if cuts is not None:
        cuts[i] = run


def _landside_of_storey(final: list[list], i: int, run, shared: float, storey,
                        cuts, to_xy) -> bool:
    """Whether §27 keeps ``final[i]`` groundside as a unit's LANDSIDE (#2279,
    the majority form of owner answer 47): its contact ``run`` under a
    storey's PLAN (``StoreyBand.plan``) is longer than the lateral airside
    contact ``shared`` left beside it, the storey's rise is read and the
    lot's own ground stands a storey up (``storey_edge.ground_confirms``) —
    then recorded as :func:`_keep_across` records it.  MEASURED PHLI: ``pav63`` (the pack's
    landside lot, the forecourt drive and the car parks) meets the apron
    across the terminal for 450 m and past its two ends for 90 m; its
    ground stands 4.7 m over the apron's, the storey 4.1 m."""
    from . import storey_edge as _se
    if run is None or storey is None or to_xy is None or run.length <= shared:
        return False
    h = _se.storey_height(storey, run, to_xy, plan=True)
    if h is None or _se.ground_confirms(storey, final[i][2], run, h) is not True:
        return False
    _keep_across(final, i, run, storey, cuts, to_xy, h)
    final[i][4] = dict(final[i][4], **{_se.STOREY_LANDSIDE_KEY: 1.0})
    return True


def _by_access(final: list[list], i: int, new: str, flip: dict, reached,
               access: Access, rules: Rules, was_road: list, grown: list,
               cuts: dict | None) -> int:
    """RULINGS 2026-12-02b (1) (2) -- replaces lane lphlicls's share test:
    "Whether a pavement becomes apron has to do with access, not a
    percentage of it's outline".  ``final[i]`` met §27's edge; it becomes
    ``new`` (``flip`` its evidence) only where an aircraft of the airport's
    smallest code reaches it (``reached``, :class:`reachability.Access`).
    None of it: it keeps its verdict, marked ``ACCESS_KEY``.  All of it
    (bar a fringe the wing overhangs): it flips whole.  Both: it is SLICED
    where the sweep stops (``reachability.split_by_reach``) -- the
    building's airside frontage line or the narrowest passage -- the
    aircraft side ``<ref>#apron<k>`` flips, the rest keeps its role and
    ``final[i]``'s index (handed to ``cuts`` for ``rejoin_unsplit``); the
    pieces wait in ``grown`` for the round's end.  Returns 1 when anything
    flipped.  MEASURED PHLI ``pav58`` ("parking6"): see REPORT-lapron."""
    f = final[i]
    r = access.r
    passage = round(2.0 * r, 2)
    if r <= 0.0:
        final[i] = [new, f[1], f[2], None, flip, new]
        return 1
    floor = 2.0 * r * r
    air, far = (([], [f[2]]) if reached.is_empty
                else split_by_reach(f[2], reached, r, floor))
    if not air:
        final[i][4] = dict(f[4], **{ACCESS_KEY: passage})
        return 0
    if not far:
        final[i] = [new, f[1], f[2], None, dict(flip, **{ACCESS_KEY: passage}), new]
        return 1
    grid = float(rules.cells.snap_grid_m)
    lot, apron = cell_pieces(far, grid), cell_pieces(air, grid)
    if not lot or not apron:
        return 0
    ev = dict(f[4], **{ACCESS_KEY: passage, "apron_access_sliced": 1.0})
    final[i] = [f[0], f[1], lot[0], f[3], ev, *f[5:]]
    for k, p in enumerate(lot[1:], 1):
        grown.append([f[0], f"{f[1]}#lot{k}", p, f[3], ev, *f[5:]])
        was_road.append(was_road[i])
    for k, p in enumerate(apron, 1):
        grown.append([new, f"{f[1]}#apron{k}", p, None,
                      dict(flip, **{ACCESS_KEY: passage, "apron_access_slice_of": str(f[1])}), new])
        was_road.append(was_road[i])
    if cuts is not None:
        cuts[i] = None
    return 1


def airside_edge_flip(final: list[list], cells, law: Law,
                       rules: Rules, roads=(),
                       road_class: _t.AbstractSet[int] | None = None,
                       storey=None, storey_cuts: dict | None = None,
                       to_xy=None, fences=None,
                       stands: _t.Sequence[Polygon] = (),
                       access_cuts: dict | None = None) -> tuple[int, int]:
    """§27 AN AIRSIDE EDGE MAKES A LOT AIRSIDE (owner RULINGS 2026-09-12c:
    "shapeID 81 ... cannot be groundside because it shares a long edge
    with an apron. Something can only be groundside if it has no
    connection to airside other than a service road"), as extended by
    2026-09-12f: ROADS FLIP TOO AND THE EXEMPTION IS A MOUTH.

    THE ONE DERIVATION SITE (08-30l).  Every groundside verdict — the
    `lot` / `strip` source branch, the 11ac demotion, the 04u open
    default — passes through this pass, so the rule is spelled once and
    `side` stays a pure function of `role` (`law.tables.role_side`): no
    consumer changes.

    A `parking_lot` / `service_road` / `service_junction` face whose
    boundary runs at least ``rules.lot.airside_edge_min_m`` LATERALLY
    along airside pavement (`side = airside` in `precedence.toml`, less
    `building`) becomes `apron` — and a STRIP-CLASS face (one born
    `service_road` / `service_junction`) needs that contact to be at
    least ``rules.lot.road_airside_edge_frac`` OF ITS PERIMETER as well
    (§37 (2), owner RULINGS 2026-09-13q item 7).  What keeps a shape groundside is no
    longer the NEIGHBOUR'S ROLE but the SHAPE OF THE CONTACT: a free road
    meeting it END-ON at the road's mouth (``_is_mouth``).  Slivers never
    flip.  Flips PROPAGATE — a lot beside a road that became apron is
    beside apron — so the pass iterates to a FIXPOINT; it terminates
    because a role only ever moves groundside -> apron.

    #2134 §4.2 (4): the flip WRITES THE HOST'S CLASS — ``apron`` only where
    the majority of the face's lateral airside contact is NOT the taxi family
    (12c "shares a long edge with an apron"; a runway's edge as before);
    where the taxi family is the majority a lot or open page becomes
    ``junction`` and a mapped road stays the road (owner Q2
    2026-11-17T14:34Z).  A taxi-hosted flip is no host for the
    next round: propagation roots at aprons only.

    Returns ``(faces flipped, iterations)``.

    v1 carried the first half as the AIRSIDE-ADJACENCY VETO
    (`auto_patch/junction_repair.py:2752-2789`, owner 2026-07-27); the v2
    port dropped it, and `roles.py`'s lot branch has minted `parking_lot`
    unconditionally ever since.

    ``roads`` are the free-road CENTRELINES (``ev.truck_chains``' lines):
    a contact one of them enters a face through is a mouth
    (``_centreline_mouth``, issue #2 CYXY-1).

    ``road_class`` (spec §59 (2) 2, owner RULINGS 2026-10-08c (6)), when
    given, is the ROAD-BY-EVIDENCE verdict handed in: the indices of
    ``final`` that are road-class, whatever role they were born with (a gap
    piece is born ``groundside_pavement``; ``roles._road_evidence`` says
    whether a road reaches it).  ``None`` reads the born role, as ever.

    ``storey`` (``classify.storey_edge.StoreyBand``), when given, is the
    plan footprint of the pack units' UPPER STOREYS: a contact's run across
    it is no apron contact (owner answer 47, 2026-10-20, #1099;
    ``_lateral_airside_m``).  A face that run alone kept groundside carries
    ``storey_edge.STOREY_M_KEY`` / ``STOREY_Y_KEY`` (the storey's rise,
    read through ``to_xy``), and its run lands in ``storey_cuts`` (face
    index -> run) for ``storey_edge.knife_storeys``.

    RULINGS 2026-11-13s: a MAPPED CAR PARK (``mapped_car_park``) never
    flips, and ``fences`` (``fence_division._FenceBand``), when given, are
    the fences: a contact's run a fence runs along is no apron contact, so
    airside never crosses a fence.

    ``stands`` (``classify/gap_stands.stand_ground``, #2113) are the aircraft
    stands' ground on the gap sheets, minted only later: airside contact
    for this pass, never cells.

    RULINGS 2026-12-02b: a face that meets the edge test flips only where
    an aircraft of the airport's smallest code reaches it from a taxi face,
    a runway or a stand, never across a fence (``_by_access``); a face it
    SLICES lands in ``access_cuts`` (index -> None), for
    ``fence_division.rejoin_unsplit``'s ``keep``.
    """
    min_m = float(rules.lot.airside_edge_min_m)
    frac = float(rules.lot.road_airside_edge_frac)
    factor = float(rules.lot.mouth_width_factor)
    weld_m = float(law.tables.emit.identity.weld_spacing_m)
    road_ctx = _Roads(roads, weld_m, rules.service.free_max_width_m,
                      rules.service.min_run_m)
    #: a face OFFERS A MOUTH by the role it was BORN with: a road that
    #: became apron in an earlier round still meets its neighbour end-on.
    #: A §110 RIBBON (``open_default.unclassified_groundside_role``,
    #: ``road_by_proportions``) is a road by its SHAPE, not by EVIDENCE: it
    #: offers no mouth and owes no §37 (2) share — it is judged as the LOT
    #: it would otherwise have been (HECA ``dsf:objpav0``, lane hecamove
    #: 2026-10-02: a 7.1 x 43 m remnant joining two airside junction faces
    #: end-on read both contacts as its own mouths and stayed groundside).
    was_road = ([f[0] in _ROAD_ROLES and not f[4].get("road_by_proportions")
                 for f in final] if road_class is None
                else [i in road_class for i in range(len(final))])
    fixed = [(Polygon(c.ring, c.holes), False) for c in cells
             if c.role != "building" and c.side == "airside"]
    #: #2099 G2 / #2134: the taxi family's faces, read apart — a flank car
    #: park, and the HOST whose class a flipped face takes
    taxi = frozenset(law.tables.precedence.taxi_family.members)
    fixed_taxi = [c.role in taxi for c in cells
                  if c.role != "building" and c.side == "airside"]
    fixed += [(g, False) for g in stands]
    fixed_taxi += [False] * len(stands)  # a stand's ground is no taxi face
    flipped = 0
    rounds = 0
    cache: dict = {}
    # 12-02b: the aircraft is the airport's smallest; it starts on a taxi
    # face, a runway or a stand, and never crosses a fence
    seed_roles = taxi | frozenset(law.tables.precedence.runway_family.members)
    seeds = ([f[2] for f in final if f[0] in seed_roles]
             + [Polygon(c.ring, c.holes) for c in cells if c.role in seed_roles] + list(stands))
    access = Access(smallest_half_width(law, [f[3] for f in final if f[0] in taxi]
                                        + [c.code_letter for c in cells if c.role in taxi]) or 0.0,
                    weld_m, None if fences is None else
                    unary_union([ln.buffer(0.05) for ln in fences.lines]))
    access_read = False
    grown: list[list] = []
    while True:
        rounds += 1
        # a face §27 made TAXI FAMILY is no host: propagation roots at
        # aprons only (#2134 §4.2 (4))
        live = [(f[2], was_road[i], f[0] in taxi) for i, f in enumerate(final)
                if f[0] != "building" and role_side(law, f[0]) == "airside"
                and not f[4].get(_TAXI_HOST_KEY)]
        live += [(t[0], t[1], k) for t, k in zip(fixed, fixed_taxi, strict=True)]
        live = [t for t in live if not t[0].is_empty]
        air = [(t[0], t[1]) for t in live]
        #: #2099 G2 / #2134: the same airside less the taxi family
        apron_air = [(t[0], t[1]) for t in live if not t[2]]
        apron_tree = STRtree([t[0] for t in apron_air]) if apron_air else None
        if not air:
            return flipped, rounds
        tree = STRtree([t[0] for t in air])
        moved = 0
        access.tree, access_read = None, False
        for i, f in enumerate(final):
            role, face, evid = f[0], f[2], f[4]
            if role not in EDGE_CANDIDATES:
                continue
            per = face.length
            if per <= 0.0 or face.area / per < _LOT_SLIVER_RADIUS_M:
                continue
            if _road_neck(evid) or mapped_car_park(evid, rules):
                continue
            across: list = []
            shared = _lateral_airside_m(face, was_road[i], tree, air, weld_m,
                                        factor, cache, road_ctx,
                                        None if storey is None else storey.geom, across,
                                        fences)
            if shared < min_m:
                run = unary_union(across) if across else None
                if run is not None and run.length >= min_m:
                    _keep_across(final, i, run, storey, storey_cuts, to_xy)
                continue
            # #2279 A LOT THAT MEETS THE APRON MOSTLY ACROSS A STOREY IS THE
            # UNIT'S LANDSIDE: its runs past the unit's ends are no apron of
            # its own when its ground confirms the storey (the cut-back takes
            # them with the rest, ``storey_edge.knife_storeys``)
            if not was_road[i] and storey is not None:
                across = []
                rest = _lateral_airside_m(face, False, tree, air, weld_m, factor, cache,
                                          road_ctx, storey.plan, across, fences)
                if _landside_of_storey(final, i, unary_union(across) if across else None,
                                       rest, storey, storey_cuts, to_xy):
                    continue
            # §37 (2) A ROAD FLIPS BY SHARE, A LOT BY EDGE (owner RULINGS
            # 2026-09-13q KCLT item 7, over 13j item 7).  A STRIP-class
            # face — one born a road, a road BY EVIDENCE — is a LINE
            # through the airport, and a line that grazes an apron for a
            # few metres of a kilometre-long perimeter has not become
            # apron; the owner's 12c sentence is about a shape that SITS
            # against airside pavement.  So a road needs a SHARE of its
            # perimeter, not merely an edge.  Measured at KCLT: shapeID
            # 791 (`dsf:pol82`, 8.4 m wide, 575 m of road centreline, no
            # taxi centreline) flipped on 25.8 m of 1,203 m — 2.1 % — and
            # then stood +12.33 m off its ground under the apron's 1.5 %.
            # LEMD's 61 apron-side lanes run ALONGSIDE their apron (edges
            # to 828 m) and keep their flip.  A LOT is unchanged.
            if was_road[i] and shared < frac * per:
                continue
            other_m = 0.0 if apron_tree is None else _lateral_airside_m(
                face, was_road[i], apron_tree, apron_air, weld_m, factor, cache,
                road_ctx, None if storey is None else storey.geom, None, fences)
            # owner 2026-11-16T14:18Z (#2099 G2): a mapped car park beside a TAXIWAY is a
            # car park; it flips only on an edge of airside that is not the
            # taxi family (an apron, a runway), measured the same way
            if _flank_car_park(evid, rules) and other_m < min_m:
                final[i][4] = dict(evid, taxiway_flank_m=round(float(shared), 1))
                continue
            # #2134 §4.2 (4) §27 WRITES THE HOST'S CLASS: where the MAJORITY
            # of the lateral airside contact is the TAXI FAMILY, owner Q2
            # (2026-11-17T14:34Z): "a parking lot touching a taxiway becomes
            # taxi-family (junction), never apron; a mapped road touching a
            # taxiway stays a road".  Beside an apron (12c: "shares a long
            # edge with an apron") or a runway (§40 (3): no taxi-family face
            # beside the runway's own band) the verdict stays apron.
            host_apron = other_m >= min_m and 2.0 * other_m >= shared
            if not host_apron and was_road[i]:
                final[i][4] = dict(evid, airside_edge_m=round(float(shared), 1),
                                   airside_edge_road_kept=1.0)
                continue
            new = "apron" if host_apron else "junction"
            flip = dict(evid, kind=new, airside_edge_m=shared, airside_edge_other_m=other_m,
                        airside_edge_flip=1.0, airside_edge_round=float(rounds),
                        airside_edge_was=role,
                        **({} if host_apron else {_TAXI_HOST_KEY: 1.0}))
            # 12-02b (1) (2): APRON ONLY WHERE AN AIRCRAFT REACHES IT
            # (``_by_access``); a taxi-hosted flip is #2134's (never apron)
            if not host_apron:
                final[i] = [new, f[1], face, None, flip, new]
                moved += 1
                continue
            if access.tree is None and not access_read:
                access.round([t[0] for t in live], seeds)
                access_read = True
            near = [air[int(j)][0] for j in tree.query(face.buffer(access.r * 3.0 + weld_m))]
            moved += _by_access(final, i, new, flip, access.reached(face, near), access,
                                rules, was_road, grown, access_cuts)
        final.extend(grown)
        grown.clear()
        flipped += moved
        if moved == 0:
            return flipped, rounds
