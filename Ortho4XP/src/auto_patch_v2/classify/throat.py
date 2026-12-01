"""A TAXI ROUTE THROUGH AN APRON SHEET IS TAXIWAY UP TO THE STANDS (owner
RULINGS 2026-11-30i, GEML #2349).

A 1300 startup on a cell refuses it the corridor kind (``roles`` #262) and
the WHOLE cell is apron with no route-proximity cut (05x): the throat the
taxi route climbs through and the stands it climbs to are one sheet under
the apron's cap and its 1 % preference (GEML ``pav1``: one sheet from the
runway edge to the stands, the forecourt 1.9 m under its ground).

:func:`split_throats` reads every such cell once, over the finished slice:

* a ROUTE is a through chain (``roles._through_routes``: a gate lead-in is
  none) running along or across the cell;
* a stretch of it is AT THE STANDS within ``[design] stand_zone_radius_m``
  of the foot of a 1300 startup standing abeam of it — no farther off than
  ``apron.route_proximity_m`` and with pavement all the way between; what is
  left of the route is its throat stretches;
* the THROAT is the cell within the route's taxiway half width
  (``[taxi] width_m`` at the chain's letter) plus a taxiway shoulder
  (``apron.arm_road_max_width_m``, RULINGS 2026-11-10m) of a throat stretch,
  less every stand's own ground, where the route runs on it for a neck's
  length (``apron.neck_length_m``); it borders the taxi family or the runway
  (a MOUTH), and the stands it leads to are left on the cell.  A remainder
  holding no stand, at most a tight junction (``junction.max_area_m2``, the
  05x pocket test), and a strip along it no wider than a taxiway shoulder
  are throat too.
* only where the taxiway's own law grants MORE SLOPE than the apron's (the
  ruling's word: the climb): ICAO letters A and B.  At an equal cap a split
  changes no law the climb needs, and none is made.

The throat is a ``junction`` cell of the same page at the route's letter,
exactly as 05x mints one, so every consumer already reads it; the rest
stays the apron it was.  No route, no split; a stand's ground is never cut.
Nothing here names an airport; build-time impact: a few line and buffer
operations per startup-refused cell.
"""
from __future__ import annotations

import typing as _t

import shapely
import shapely.ops
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from ..geom.parts import line_parts
from ..law.tables import role_cap
from .evidence import Chain, polygon_parts
from .gap_stands import holds_stand
from .open_default import REST_KEY
from .rules import Rules

__all__ = ["REST_KEY", "THROAT_KEY", "split_throats"]

#: the evidence mark of a throat cell (``REST_KEY``: the apron left beside it)
THROAT_KEY = "apron_throat"
#: the refusal (#262) whose cells this pass reads
_REFUSED = "startup_refused_corridor"


def _steeper(chain: Chain, law) -> bool:
    """Does ``chain``'s letter grant a taxiway more slope than an apron?"""
    taxi = role_cap(law, "junction", None, chain.letter)
    apron = role_cap(law, "apron")
    return taxi is not None and taxi.longitudinal > apron.longitudinal


def _half_width(chain: Chain, law, rules: Rules) -> float:
    """Half the taxiway width at the chain's letter plus its shoulder."""
    tbl = law.ruleset.taxi.width_m
    by = (tbl.by_letter or {}) if tbl is not None else {}
    width = by.get(chain.letter, tbl.default if tbl is not None else 0.0)
    return 0.5 * float(width) + float(rules.apron.arm_road_max_width_m)


def _stretches(line: LineString, face: Polygon, pavement, stands, law,
               rules: Rules) -> list[LineString]:
    """``line``'s parts on ``face`` that are NOT at the stands."""
    r = float(law.tables.emit.design.stand_zone_radius_m)
    tol = float(rules.cells.on_tol_m)
    spans: list[tuple[float, float]] = []
    for p in stands:
        s = line.project(p)
        if s <= 0.0 or s >= line.length:
            continue                       # beyond an end: not abeam
        foot = line.interpolate(s)
        if foot.distance(p) > rules.apron.route_proximity_m:
            continue
        sight = LineString([p, foot])
        if sight.difference(pavement).length <= tol:
            spans.append((s - r, s + r))
    here = line.intersection(face.buffer(tol))
    if spans:
        here = here.difference(unary_union(
            [shapely.ops.substring(line, max(a, 0.0), min(b, line.length)).buffer(0.01)
             for a, b in spans]))
    return [ln for ln in line_parts(here) if ln.length >= rules.cells.min_shared_m]


def _throat(face: Polygon, chains: _t.Sequence[Chain], pavement, stand_tree,
            law, rules: Rules) -> list[tuple[Polygon, str | None]]:
    """``face``'s throat parts, each with its route's letter (module doc):
    one band per letter, a run of ``apron.neck_length_m`` or more, the
    stricter letter keeping the ground two bands share."""
    r = float(law.tables.emit.design.stand_zone_radius_m)
    stands = [] if stand_tree is None else [
        Point(stand_tree.geometries[int(i)]) for i in stand_tree.query(
            face.buffer(rules.apron.route_proximity_m))]
    taken = unary_union([p.buffer(r) for p in stands]) if stands else Polygon()
    chains = [c for c in chains if _steeper(c, law)]
    runs = {c.id: _stretches(c.line, face, pavement, stands, law, rules)
            for c in chains}
    ids = {id(ln): c for c in chains for ln in runs[c.id]}
    lines = [ln for c in chains for ln in runs[c.id]]
    keep = []
    for ln in lines:                       # a run is read over the joined lines
        group = [ln]
        for q in lines:
            if q not in group and any(q.distance(g) <= rules.apron.through_join_tol_m
                                      for g in group):
                group.append(q)
        if sum(g.length for g in group) >= rules.apron.neck_length_m:
            keep.append(ln)
    by: dict[str, list] = {}
    for ln in keep:
        c = ids[id(ln)]
        by.setdefault(c.letter or "", []).append(ln.buffer(
            _half_width(c, law, rules), cap_style="flat", join_style="mitre",
            mitre_limit=2.0))
    out: list[tuple[Polygon, str | None]] = []
    for letter in sorted(by, reverse=True):
        cut = shapely.set_precision(
            face.intersection(unary_union(by[letter])).difference(taken),
            rules.cells.snap_grid_m)
        got = [p for p in polygon_parts(cut) if p.area >= rules.cells.min_area_m2
               and sum(ln.intersection(p.buffer(rules.cells.on_tol_m)).length
                       for ln in keep) >= rules.apron.neck_length_m]
        out += [(p, letter or None) for p in got]
        taken = unary_union([taken, *got])
    return out


def _fringe(rest: Polygon, cut, rules: Rules) -> list[Polygon]:
    """The strips of ``rest`` along the throat ``cut`` no wider than a
    taxiway shoulder (what the opening at that width drops and whose mean
    depth off the throat's edge is within it): the throat's own."""
    w = float(rules.apron.arm_road_max_width_m)
    wide = rest.buffer(-0.5 * w).buffer(0.5 * w, join_style="mitre")
    out = []
    for p in polygon_parts(shapely.set_precision(
            rest.difference(wide), rules.cells.snap_grid_m)):
        run = p.boundary.intersection(cut.buffer(rules.cells.snap_grid_m)).length
        if p.area >= rules.cells.min_area_m2 and p.area <= w * run:
            out.append(p)
    return out


def split_throats(scored: list[tuple], taxi_family: tuple[str, ...], touching,
                  runway: _t.Sequence[Polygon], pavement, stand_tree, law,
                  rules: Rules) -> dict[str, float]:
    """Split the throat off every startup-refused apron row of ``scored``
    (``roles.classify``'s rows), in place: the throat rows replace it as
    ``junction`` at their route's letter, the stands' side stays its apron.
    ``touching(face)`` gives the through chains on it.  Returns the stats."""
    stats = {"apron_throats": 0, "apron_throat_m2": 0.0}
    taxi = [f for f, role, *_r in scored if role in taxi_family] + list(runway)
    tol = float(rules.cells.on_tol_m)
    out: list[tuple] = []
    for row in scored:
        face, role, ref, _letter, evid, net = row
        chains = touching(face) if role == "apron" and evid.get(_REFUSED) else []
        parts = _throat(face, chains, pavement, stand_tree, law, rules) \
            if chains else []
        parts = [(p, x) for p, x in parts
                 if any(p.distance(t) <= tol for t in taxi)]
        if not parts:
            out.append(row)
            continue
        cut = unary_union([p for p, _x in parts])
        strips = [q for p in polygon_parts(face.difference(cut))
                  if holds_stand(p, stand_tree) for q in _fringe(p, cut, rules)]
        parts += [(q, min(parts, key=lambda t: t[0].distance(q))[1]) for q in strips]
        cut = unary_union([p for p, _x in parts])
        rest = [p for p in polygon_parts(shapely.set_precision(
            face.difference(cut), rules.cells.snap_grid_m))
            if p.area >= rules.cells.min_area_m2]
        kept = [p for p in rest if holds_stand(p, stand_tree)
                or p.area > rules.junction.max_area_m2]
        if not any(holds_stand(p, stand_tree) for p in kept):
            out.append(row)                # it leads to no stand of the cell
            continue
        for p in rest:
            if p not in kept:              # a pocket only the throat reaches
                parts.append((p, min(parts, key=lambda t: t[0].distance(p))[1]))
        for letter in sorted({x or "" for _p, x in parts}):
            for p in polygon_parts(unary_union(
                    [q for q, x in parts if (x or "") == letter])):
                stats["apron_throats"] += 1
                stats["apron_throat_m2"] += p.area
                out.append((p, "junction", ref, letter or None, dict(
                    evid, kind="junction", area_m2=p.area, letter_chains=1.0,
                    **{THROAT_KEY: 1.0}), net))
        out += [(p, role, ref, None, dict(evid, **{REST_KEY: 1.0}), net)
                for p in kept]
    scored[:] = out
    return stats
