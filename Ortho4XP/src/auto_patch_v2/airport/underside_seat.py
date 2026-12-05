"""AN ADMITTED UNIT WRITTEN WHOLE AT ITS UNDERSIDE ZERO (owner RULINGS
2026-11-25m (4), 25n (2)/(3); spec ``docs/specs/underside-height-map-20261125.md``
§2 S1-S3, step 2; census rows U13, U15-U17).

A footprint unit whose underside map (``airport/unit_underside``) the
admission test passes (``underside_admission.admit``: a recognised
COMPOSITE welded to airside, or MIS-ZEROED with the ground confirming) is
written WHOLE before the mesh: every row of its map as ``OBJECT_MSL`` with
the frame's ``y = 0`` at ``z0 = D - t`` -- ``D`` the level of the pad its
ground contacts stand on (its AIRSIDE contacts first: 25n Q2, a building
touching airside is welded to it) read as the object stage reads a pad
(the median over every face of the ref, ``pad_block_seat.pad_levels`` on
the graded surface's ``building`` faces), ``t`` the floor those contacts
stand at.  A composite whose ``t`` agrees with today's base within
``underside_admission.COHERENT_M`` keeps today's zero ``D - base``: the
two zeros are one (S3 (a), identity).

ONE SEAT PER ROW: the rows go into the rebake's ``exclude`` -- the pack
partition drops them (no body split, no per-body anchor, no unit vote,
touch, carry or post-mesh re-seat: U15-U17's bypass) -- and their records
(seat :data:`SEAT`, ``terrain_shaped.row_seats`` writes them) into
``authored_seats``.  S2: a row of no map (a footless roof, a canopy) whose
plan box stands half or more inside the unit's ground-contact plan rides
it, at ``z0`` plus its lift over the unit's own -- a row of the unit's
own origin set (a pack ``Unit``: one anchor) only; for a COMPOSITE every
other row of its origin set rides it (25l: the set is one group).

DOUBT KEEPS TODAY'S SEAT (13r; S3, S5): a coherent unit (nothing to
change), a unit off every pad, a row another seat already holds
(``taken``: kept walls and pits, plates, floors, models, shells, portals),
a library object (a person, a lamp: S5's isolated objects), a row
carrying a deck of a deck family or a walled plate, a converted
``OBJECT_MSL`` row (``zero_y``), a unit whose rows carry parts of a
grounded unit outside its map (one row cannot take two zeros), and a
unit whose rows disagree on their lift.

Nothing here names a pack, a resource or an airport."""
from __future__ import annotations

import typing as _t

import numpy as np

from .terrain_shaped import UNDERSIDE_SEAT as SEAT
from .underside_admission import COHERENT_M, admit

__all__ = ["SEAT", "ADMITTED", "DECK_KINDS", "contact_samples", "seat_records", "log_line"]

#: the verdicts written whole (S3 (b), (c)); (a) coherent stays on today's
#: path: its zero is today's by definition
ADMITTED = ("mis-zeroed", "composite")
#: the most ground contacts a unit's pad lookup reads
SAMPLES_MAX = 64
#: the least share of a rider's plan box inside the unit's plan (S2)
RIDER_SHARE = 0.5
#: the deck kinds of a deck family (S5: never written whole by a building)
DECK_KINDS = ("flag", "signature")


def contact_samples(m: _t.Any, airside: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """Up to :data:`SAMPLES_MAX` frame points of ``m``'s ground contacts,
    its airside stations instead when it has any and ``airside`` (25n Q2:
    the airside it touches sets D)."""
    g = m.layers
    ii, jj = np.nonzero(m.plan & np.isfinite(g.foot))
    e, n = g.centres(ii, jj)
    air = np.asarray(m.airside, dtype=bool)
    if airside and air.any():
        e, n = m.e[air], m.n[air]
    k = max(1, -(-len(e) // SAMPLES_MAX))
    return e[::k], n[::k]


#: :func:`_pad_beside`'s projected pads, HOISTED (#2206): every call
#: projected every pad's ring point by point (KATL 94-117 s of the seat and
#: the perimeter population).  One slot, held against the pads object AND
#: the projection (both held here, so neither ``id`` is reused while
#: cached): the rings' frame boxes at once, each polygon the first time a
#: call's window reaches it -- the same polygons, built the same way.
_BESIDE: dict[str, _t.Any] = {"pads": None, "to_xy": None}


def _projected(pads: _t.Sequence[_t.Any], to_xy: _t.Callable):
    """``(rings, boxes, polys, refs)`` of ``pads`` in the frame: each ring's
    projected points, an ``(n, 4)`` array of ``x_min, x_max, y_min,
    y_max``, the polygon cache (index -> polygon) and each pad's ref -- :data:`_BESIDE`."""
    slot = _BESIDE
    if slot["pads"] is not pads or slot["to_xy"] is not to_xy:
        rings = [[to_xy(lo, la) for la, lo in p.ring] for p in pads]
        boxes = np.array([(min(q[0] for q in xy), max(q[0] for q in xy),
                           min(q[1] for q in xy), max(q[1] for q in xy)) for xy in rings],
                         dtype=float).reshape(-1, 4)
        slot.update(pads=pads, to_xy=to_xy, rings=rings, boxes=boxes, polys={},
                    refs=[str(p.ref) for p in pads])
    return slot["rings"], slot["boxes"], slot["polys"], slot["refs"]


def _pad_beside(e: np.ndarray, n: np.ndarray, pads: _t.Sequence[_t.Any],
                to_xy: _t.Callable, reach_m: float) -> "str | None":
    """The pad ref most of the frame points ``(e, n)`` stand within
    ``reach_m`` of (each point counts for its nearest pad), or ``None``.
    A perimeter station stands on the unit's EDGE, a cell or so outside
    the pad drawn under it.  The pads' projection is held per pads object
    (:func:`_projected`)."""
    import shapely
    from shapely.geometry import Polygon
    rings, bx, cache, ref_of = _projected(pads, to_xy)
    x0, x1, y0, y1 = e.min() - reach_m, e.max() + reach_m, n.min() - reach_m, n.max() + reach_m
    near_box = ~((bx[:, 1] < x0) | (bx[:, 0] > x1) | (bx[:, 3] < y0) | (bx[:, 2] > y1))
    refs, polys = [], []
    for k in np.flatnonzero(near_box).tolist():
        g = cache.get(k)
        if g is None:
            g = cache[k] = Polygon(rings[k]).buffer(0.0)
        if not g.is_empty:
            refs.append(ref_of[k])
            polys.append(g)
    if not polys:
        return None
    tree = shapely.STRtree(polys)
    near, dist = tree.query_nearest(shapely.points(e, n), max_distance=reach_m,
                                    return_distance=True, all_matches=False)
    if not len(dist):
        return None
    hits: dict[str, int] = {}
    for k in near[1]:
        hits[refs[int(k)]] = hits.get(refs[int(k)], 0) + 1
    return max(sorted(hits), key=lambda r: hits[r])


def _unit_pad(m: _t.Any, pads: _t.Sequence[_t.Any], to_ll: _t.Callable,
              to_xy: "_t.Callable | None" = None, reach_m: float = 0.0
              ) -> tuple["str | None", "float | None"]:
    """``(pad ref, D)``: the pad holding the plurality of ``m``'s sampled
    contacts (:func:`contact_samples`, its airside stations first, else --
    the airside they meet is apron, not a pad -- its ground contacts;
    ``placement_family.pad_plurality``, folded over every face of its ref)
    and its level, the median of its heights (``pad_block_seat.pad_levels``:
    the one pad datum rule the object stage seats on); ``(None, None)`` off
    every pad.  With ``to_xy`` and ``reach_m``, a unit whose contacts no pad
    holds takes the pad they stand beside (:func:`_pad_beside`, the
    airside stations first).  MEASURED ELLX ``firestation``: none of its 86
    airside stations stands inside a pad; they stand 0.1-1.2 m (median)
    outside ``building21`` (366.52), the pad drawn under its lower storey."""
    from .pad_block_seat import pad_levels
    from .placement_family import pad_plurality
    if not pads:
        return None, None
    p = None
    for airside in (True, False):
        e, n = contact_samples(m, airside)
        cc = [(*to_ll(float(x), float(y)), 0.0, 0.0) for x, y in zip(e, n, strict=True)]
        p = pad_plurality(cc, pads) if cc else None
        if p is not None:
            break
    if p is None and to_xy is not None and reach_m > 0.0:
        from .anchor_rule import fold_pad_ref
        for airside in (True, False):
            e, n = contact_samples(m, airside)
            ref = _pad_beside(e, n, pads, to_xy, reach_m) if len(e) else None
            if ref is not None:
                p = fold_pad_ref(pads, ref)
                break
    if p is None:
        return None, None
    lv = pad_levels(pads, [p.ref]).get(p.ref)
    return (str(p.ref), None if lv is None else float(lv))


def _clusters_of_rows(airport) -> dict[str, set[str]]:
    """``{row id: the cluster ids holding a part of it}``."""
    part = getattr(airport, "partition", None)
    if part is None:
        return {}
    row_of = {p.pid: str(m.id) for u in part.units for m in u.members for p in m.parts}
    out: dict[str, set[str]] = {}
    for c in getattr(airport, "clusters", None) or ():
        for q in getattr(c, "pids", ()) or ():
            if q in row_of:
                out.setdefault(row_of[q], set()).add(str(c.id))
    return out


def _whole_refusal(m: _t.Any, rows: _t.Sequence[str], by_id: _t.Mapping[str, _t.Any],
                  taken: _t.AbstractSet[str], clusters_of: _t.Mapping[str, set],
                  mapped: _t.AbstractSet[str], storey_m: float = 3.0,
                  pack_root: str = "") -> "str | None":
    """Why ``m``'s rows cannot be written whole (module doc, DOUBT), or
    ``None``.  ``mapped``: the cluster ids carrying a map (a grounded
    unit); ``clusters_of``: :func:`_clusters_of_rows`.  A COMPOSITE's rows
    are its author's one frame: the other buildings they carry ride it;
    one whose airside floor stands at its frame's zero (``|t|`` under
    ``storey_m``) within ``underside_admission.MIS_ZEROED_M`` of its base is
    one today's readers already seat there (spec F1; ELLX Terminal-A,
    ``t`` +0.14 against its walls' +0.06) and keeps today's seat."""
    from .underside_admission import MIS_ZEROED_M
    mine = set(str(m.unit).split("+"))
    if m.composite and abs(float(m.t)) < storey_m \
            and abs(float(m.t) - float(m.base or 0.0)) < MIS_ZEROED_M:
        return "today's readers seat its airside floor"
    lifts = set()
    for r in rows:
        o = by_id.get(r)
        if o is None:
            return "row not loaded"
        if _library(o, pack_root):
            return "library object"
        if r in taken or str(getattr(o, "path", "")) in taken:
            return "row seated by another rule"
        if str(getattr(o, "deck_kind", "") or "") in DECK_KINDS:
            return "deck family"
        if getattr(o, "walled_plate", None) is not None:
            return "walled plate"
        if float(getattr(o, "zero_y", 0.0) or 0.0) != 0.0:
            return "converted MSL row"
        if not m.composite and (clusters_of.get(r, set()) - mine) & mapped:
            return "row shared with another grounded unit"
        lifts.add(round(float(getattr(o, "agl_m", 0.0) or 0.0), 3))
    if len(lifts) > 1:
        return "rows disagree on their lift"
    return None


def _unit_zero(m: _t.Any, verdict: str, D: float) -> float:
    """``z0`` of an admitted map (module doc): ``D - t``; a composite whose
    ``t`` agrees with today's base keeps today's zero ``D - base``."""
    base = float(m.base or 0.0)
    if verdict == "composite" and abs(float(m.t) - base) < COHERENT_M:
        return D - base
    return D - float(m.t)


def _plan_polygon(m: _t.Any, widen_m: float):
    """``m``'s ground-contact plan ``P`` as one frame polygon, widened."""
    from shapely.geometry import box
    from shapely.ops import unary_union
    g = m.layers
    ii, jj = np.nonzero(m.plan)
    e, n = g.centres(ii, jj)
    h = 0.5 * g.step
    cells = [box(x - h, y - h, x + h, y + h) for x, y in zip(e, n, strict=True)]
    return unary_union(cells).buffer(float(widen_m)) if cells else None


def _library(o: _t.Any, pack_root: str) -> bool:
    """A row of a LIBRARY (S5: a stock or third-party catalogue asset -- a
    person, a lamp -- is an isolated object, never a unit written whole):
    a ``lib/`` virtual path, or a file resolved outside the pack's folder.
    MEASURED PHLI ``nss-lib/_people/nss-woman-01.obj`` (S3 read her
    mis-zeroed 0.9 m)."""
    import os

    from .obj8 import is_stock_library_resource
    if is_stock_library_resource(str(getattr(o, "path", ""))):
        return True
    got = getattr(o, "resolved", None)
    if not pack_root or not got:
        return False
    root = os.path.abspath(pack_root)
    return not os.path.abspath(str(got)).startswith(root + os.sep)


def _rides(o: _t.Any) -> bool:
    """Whether row ``o`` may ride a unit written whole: no deck of a deck
    family, no walled plate, no converted ``OBJECT_MSL`` zero."""
    return not (str(getattr(o, "deck_kind", "") or "") in DECK_KINDS
                or getattr(o, "walled_plate", None) is not None
                or float(getattr(o, "zero_y", 0.0) or 0.0) != 0.0)


def _riders(m: _t.Any, objects: _t.Sequence[_t.Any], free: _t.AbstractSet[str],
            widen_m: float) -> list:
    """S2: the rows of ``free`` (no map, not taken) whose plan box stands
    :data:`RIDER_SHARE` or more inside ``m``'s plan widened by ``widen_m``."""
    from shapely import prepare
    plan, bx = None, None
    out = []
    for o in objects:
        b = getattr(o, "plan_bbox", None)
        if str(o.id) not in free or b is None or b.area <= 0.0 or not _rides(o):
            continue
        if plan is None:
            plan = _plan_polygon(m, widen_m)
            if plan is None:
                return []
            prepare(plan)
            bx = plan.bounds
        x0, y0, x1, y1 = b.bounds
        if x1 < bx[0] or x0 > bx[2] or y1 < bx[1] or y0 > bx[3]:
            continue
        if b.intersection(plan).area >= RIDER_SHARE * b.area:
            out.append(o)
    return out


def seat_records(airport: _t.Any, pads: _t.Sequence[_t.Any],
                 objects: _t.Sequence[_t.Any], taken: _t.AbstractSet[str],
                 widen_m: float, storey_m: float = 3.0
                 ) -> tuple[list[dict[str, _t.Any]], list[dict[str, _t.Any]]]:
    """``(records, report)``: one ``RebakePlan.authored_seats`` record per
    row of every admitted unit and its riders (module doc), and one report
    row per unit S3 admits (its ``z0``, or why it was still refused).
    ``pads``: the graded surface's object pads
    (``placement_read.pads_rims_from_graded_doc``); ``taken``: the rows
    another seat already holds; ``widen_m``: a rider's touch reach;
    ``storey_m``: ``[building_pad] low_level_min_step_m``."""
    from .underside_composite import dem_many
    maps = [m for m in (getattr(airport, "undersides", None) or {}).values()
            if not m.footless]
    if not maps or not objects:
        return [], []
    from .unit_underside import AIRSIDE_NEAR_M
    to_xy, to_ll = airport.frame.transformers()
    many = dem_many(airport.dem)
    by_id = {str(o.id): o for o in objects}
    clusters_of = _clusters_of_rows(airport)
    mapped = {u for m in maps for u in str(m.unit).split("+")}
    in_maps = {str(r) for m in maps for r in m.key if not str(r).startswith("@")}
    free = {k for k in by_id if k not in in_maps and k not in taken}
    #: a composite's origin set (a pack ``Unit``): its every row rides it
    #: (25l: its sheet makes the set one group; a roof over its edge or a
    #: building beside its sheet is still of the author's one frame)
    part = getattr(airport, "partition", None)
    set_rows = {str(u.id): {str(mm.id) for mm in u.members}
                for u in (getattr(part, "units", ()) or ())}
    held: set[str] = set()
    out: list[dict[str, _t.Any]] = []
    report: list[dict[str, _t.Any]] = []
    for m in sorted(maps, key=lambda q: q.key):
        rows = [str(r) for r in m.key if not str(r).startswith("@")]
        pad, D = _unit_pad(m, pads, to_ll, to_xy, AIRSIDE_NEAR_M)
        verdict, det = admit(m, D, np.asarray(many(m.e, m.n), dtype=float))
        if verdict not in ADMITTED or D is None:
            continue
        rep = {"unit": m.unit, "row": rows[0], "rows": len(rows), "pad": pad,
               "D": round(D, 3), "t": round(float(m.t), 3),
               "base": round(float(m.base or 0.0), 3), "verdict": verdict, **det}
        why = _whole_refusal(m, rows, by_id, taken | held, clusters_of, mapped, storey_m,
                             str(getattr(part, "pack_root", "") or ""))
        if why is not None:
            report.append({**rep, "refused": why})
            continue
        z0 = round(_unit_zero(m, verdict, D), 3)
        lift = float(getattr(by_id[rows[0]], "agl_m", 0.0) or 0.0)
        own_set = set().union(*(set_rows.get(c.split("#", 1)[0], set())
                                for c in str(m.unit).split("+"))) - taken - held - set(rows)
        # S2 riders are rows of the unit's own frame: a prop of another frame
        # (a lamp, a van, a worker of the stock library) stands on its own
        # ground (MEASURED ELLX Tower.023: 8 such rows would ride it 3.4 m up)
        riders = ([by_id[r] for r in sorted(own_set) if r in by_id and _rides(by_id[r])]
                  if m.composite else _riders(m, objects, free & own_set - held, widen_m))
        rid = {str(o.id) for o in riders}
        for o in [by_id[r] for r in rows] + riders:
            own = float(getattr(o, "agl_m", 0.0) or 0.0)
            held.add(str(o.id))
            out.append({"id": str(o.id), "resource": str(o.path), "datum": "terrain",
                        "seat": SEAT, "unit": str(m.unit)[:120], "pad": pad, "zero": z0,
                        "elevation": round(z0 + own - lift, 3),
                        **({"rider": True} if str(o.id) in rid else {})})
        report.append({**rep, "z0": z0, "riders": len(riders)})
    return out, report


def log_line(icao: str, report: _t.Sequence[_t.Mapping[str, _t.Any]]) -> str:
    """The build log's line on the units written whole."""
    took = [r for r in report if "refused" not in r]
    refused: dict[str, int] = {}
    for r in report:
        if "refused" in r:
            refused[r["refused"]] = refused.get(r["refused"], 0) + 1
    return (f"[{icao}] underside seat: {len(took)} unit(s) written whole "
            f"({sum(int(r['rows']) + int(r.get('riders', 0)) for r in took)} row(s))"
            + (": " + ", ".join(f"{str(r['unit'])[:24]} z0 {r['z0']:.2f} on {r['pad']}"
                                for r in took[:6]) if took else "")
            + (f"; refused {sum(refused.values())}: "
               + ", ".join(f"{k} {v}" for k, v in sorted(refused.items()))
               if refused else ""))
