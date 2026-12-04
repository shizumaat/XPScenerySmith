"""THE PAD SLICED AT ITS GROUP'S UNDERSIDE LEVELS (owner RULINGS 2026-12-03e,
2026-12-04a (0)/(3), 12-04f, 12-04k (2); spec ``one-seat-b2b-20261204`` C3,
stage S1 of the staged B2b plan).

Owner 2026-12-04T15:29Z: "if we have the outline of the pad, we're simply
slicing it into several pads based on the underside we already read, and each
one is set at the flat elevation read from the underside map".

A SLICE IS AN ORDINARY LOWER LEVEL (``planar/low_level.LOW_KIND``, RULINGS
2026-10-19ai) of its ROOT pad: no new landing kind, registry or cutter.  Per
root pad (a pad key, ``#k`` surplus pieces with it; no landing, strip or
plane pad) of a group the one seat seats (``airport/group_routing.
seat_plan``: no routed group is sliced, seat before slice, 12-04a (0)):

1. its OWNER is the group with the most contact cells over the pad and its
   registered levels (``airport/underside_levels``); the slice's record
   carries that ``gid`` and ``constraints/group_pads`` honours it for the
   slice and its block (one owner derivation);
2. the owner's flat levels there (``underside_levels.flat_levels``) at or
   under ``-floor_split_m`` are its LOWER levels; a level above that is the
   root's own ground (no slice);
3. each lower level is cut with ``low_level.level_cut(grow=False,
   unit_min=LEVEL_MIN_M2, piece_min=LEVEL_MIN_M2)`` (a level's piece is
   kept from ~50 m2, 12-04a (3)) -- frontage closing, airside keep-off, the
   ``#strip`` riser -- minted ``<root>/p<k>`` and registered with
   ``source = "underside"``, ``y_lo`` its ``y`` less the root's own level
   (the block's level on the ground line, C1): block-relative, so the seat
   pins it at its block's level + ``y_lo``.

STAGE S1 IS ADDITIVE: a lower level whose region holds a registered level
(the old level sources') is not cut and is listed
(``low_level_underside_overlaps``); stage S2 replaces those sources.

Nothing here names a pack, an object or an airport."""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

import numpy as np
from shapely.errors import GEOSException
from shapely.geometry import Polygon
from shapely.ops import unary_union
from shapely.strtree import STRtree

from ..geom.parts import nonempty_polygon_parts
from ..geom.valid_area import valid_area
from ..model.planar import STRIP_SUFFIX, plane_of, plane_ref
from ..model.planar import level_pad_ref as _root
from ..model.registries import Registries

__all__ = ["OVERLAP_SHARE", "slice_pads"]

#: a lower level with this share of its area on a registered level is that
#: level's (S1 leaves it to the old source)
OVERLAP_SHARE = 0.1
#: the least cells that read the root's own level (``group_pads.LEVEL_CELLS_MIN``,
#: the seat's own-level evidence)
ROOT_CELLS_MIN = 50
#: the least contact cells that give a pad an owner (``group_pads.OWN_CELLS_MIN``)
OWN_CELLS_MIN = 4


def _cells_over(polys: list, contacts: _t.Mapping[int, _t.Any]
                ) -> dict[int, dict[int, np.ndarray]]:
    """``poly index -> gid -> indices of the group's cells inside it``."""
    import shapely
    tree = STRtree(polys)
    out: dict[int, dict[int, np.ndarray]] = {}
    for gid, c in contacts.items():
        if not len(c.e):
            continue
        pi, ki = tree.query(shapely.points(c.e, c.n), predicate="within")
        order = np.argsort(ki, kind="stable")
        pi, ki = pi[order], ki[order]
        for k in np.unique(ki):
            out.setdefault(int(k), {})[gid] = pi[ki == k]
    return out


def _cell_area(c: _t.Any, ix: np.ndarray):
    """The plan of the cells ``ix``: squares on the coarsest step, their
    staircase simplified within one step (a diagonal edge is one edge,
    never a vertex per cell)."""
    import shapely
    s = float(np.max(c.step[ix]))
    keys = np.unique(np.column_stack([np.floor(c.e[ix] / s), np.floor(c.n[ix] / s)]), axis=0)
    boxes = shapely.box(keys[:, 0] * s, keys[:, 1] * s, (keys[:, 0] + 1) * s,
                        (keys[:, 1] + 1) * s)
    return valid_area(valid_area(shapely.coverage_union_all(boxes)).simplify(
        s, preserve_topology=True))


def _next_plane(key: str, refs: _t.Iterable[str]) -> int:
    """The first plane index past every ``<key>/p<k>`` already minted."""
    ks = [pl[1] for r in refs if (pl := plane_of(r)) is not None and pl[0] == key]
    return max([0, *ks]) + 1


def _root_level(c: _t.Any, ix: np.ndarray, H, storey: float) -> float:
    """The root's own level over its remaining block ``H``: the plurality
    floor of the owner's cells there on the ground line (as
    ``constraints/group_pads._level`` reads the block)."""
    import shapely

    from ..airport.underside_levels import ground_line
    from ..geom.underside_map import _floor_plane
    inside = ix[shapely.contains_xy(H, c.e[ix], c.n[ix])] if len(ix) else ix
    if not len(inside):
        return 0.0
    return round(ground_line(round(_floor_plane(c.h[inside], 0.0), 3), storey), 3)


def _under_root(lows: list, c: _t.Any, ix: np.ndarray, P, split: float, storey: float
                ) -> list:
    """The levels a slice under the root: more than ``split`` under the
    root's own level -- the plurality floor (on the ground line) of the
    owner's cells over ``P`` no lower level holds; with fewer than
    :data:`ROOT_CELLS_MIN` of those the largest lower level IS the root's."""
    import shapely

    from ..airport.underside_levels import ground_line
    from ..geom.underside_map import _floor_plane
    held = np.zeros(len(ix), dtype=bool)
    for lv in lows:
        held[lv.cells] = True
    rest = ix[~held]
    rest = rest[shapely.contains_xy(P, c.e[rest], c.n[rest])] if len(rest) else rest
    if len(rest) >= ROOT_CELLS_MIN:
        top = ground_line(round(_floor_plane(c.h[rest], 0.0), 3), storey)
    else:
        top = max(lows, key=lambda lv: (lv.area_m2, lv.y)).y
    return [lv for lv in lows if lv.y < top - split]


def slice_pads(out: list, air_polys: _t.Sequence, airport: _t.Any, law: _t.Any,
               grid: float, counts: dict, *, reg: Registries, seat: _t.Any,
               ground: _t.Sequence = ()) -> list:
    """The pad regions ``out`` with every root pad cut at its owner's lower
    underside levels (module doc); each slice registered in
    ``reg.landings``.  ``ground``: the base regions' polygons -- a slice
    keeps a riser's width off them as off another pad, so the ground beside
    the pad keeps its own level and the riser stays inside the pad."""
    from ..airport.airside_group_seat import storey_m
    from ..airport.underside_levels import (
        LEVEL_MIN_M2,
        SOURCE,
        flat_levels,
        group_contacts,
        map_groups,
    )
    from .low_level import LOW_KIND, level_cut
    if seat is None or not getattr(airport, "undersides", None) or not out:
        return out
    contacts = group_contacts(airport, map_groups(airport, seat.groups, seat.skip,
                                                  seat.adapted))
    if not contacts:
        return out
    lands = reg.landings
    roots: dict[str, list] = {}
    for r in out:
        k = _root(str(r.ref))
        if (k is not None and r.role == "building" and r.polygon is not None
                and k not in lands and plane_of(k) is None):
            roots.setdefault(k, []).append(r)
    if not roots:
        return out
    by_block: dict[str, list] = {}
    for r in out:
        rec = lands.get(str(r.ref).split("#", 1)[0])
        if rec is not None and r.polygon is not None:
            by_block.setdefault(str(_root(str(rec.get("block"))) or ""), []).append(r)
    keys = sorted(roots)
    full = [valid_area(unary_union([r.polygon for r in roots[k]]
                                   + [r.polygon for r in by_block.get(k, ())])) for k in keys]
    over = _cells_over(full, contacts)
    pl = law.tables.structures.placement
    split = float(pl.floor_split_m)
    slope = float(law.tables.emit.within_shape.pad_slope_max)
    pmin = float(law.tables.structures.building_pad.min_area_m2)
    storey = storey_m(law)
    air_tree = STRtree(list(air_polys)) if air_polys else None
    all_tree = STRtree([r.polygon for r in out if r.polygon is not None])
    all_regs = [r for r in out if r.polygon is not None]
    ground = [g for g in ground if g is not None and not g.is_empty]
    ground_tree = STRtree(ground) if ground else None
    done: dict[str, list] = {}
    made, overlaps, refused, log = [], [], [], []
    for i, key in enumerate(keys):
        cells = over.get(i)
        if not cells:
            continue
        gid, ix = max(cells.items(), key=lambda kv: (len(kv[1]), -kv[0]))
        if len(ix) < OWN_CELLS_MIN:
            continue
        c = contacts[gid]
        lows = [lv for lv in flat_levels(c.take(ix), slope_max=slope, split_m=split, log=log)
                if lv.y <= -split + 1e-9]
        if not lows:
            continue
        P = valid_area(unary_union([r.polygon for r in roots[key]]))
        landed = list(by_block.get(key, ()))
        L_reg = unary_union([r.polygon for r in landed]) if landed else None
        # a registered level's region is listed for S2 before the root
        # filter, so a level the root reads as its own is listed too
        area0 = {id(lv): _cell_area(c.take(ix), lv.cells) for lv in lows}
        held_by = set()
        for lv in lows:
            L0 = area0[id(lv)]
            if L_reg is not None and L0.intersection(L_reg).area >= OVERLAP_SHARE * L0.area:
                held_by.add(id(lv))
                overlaps.append(f"{key} y {lv.y:+.2f} {lv.area_m2:g} m2 on "
                                + ",".join(sorted({str(r.ref).split('#', 1)[0]
                                                   for r in landed
                                                   if r.polygon.intersects(L0)})))
        lows = [lv for lv in _under_root(lows, c, ix, P, split, storey)
                if id(lv) not in held_by]
        if not lows:
            continue
        own = {id(r) for r in roots[key]}
        others = [all_regs[int(j)].polygon for j in all_tree.query(P.buffer(1.0),
                                                                   predicate="intersects")
                  if id(all_regs[int(j)]) not in own]
        if ground_tree is not None:
            others += [q for j in ground_tree.query(P.buffer(1.0), predicate="intersects")
                       for q in [valid_area(ground[int(j)].difference(P))]
                       if not q.is_empty]
        air = (unary_union([air_polys[int(j)] for j in air_tree.query(P.buffer(50.0),
                                                                      predicate="intersects")])
               if air_tree is not None else Polygon())
        H, pieces = P, []
        for lv in sorted(lows, key=lambda lv: -lv.area_m2):
            L0 = area0[id(lv)]
            try:
                got = level_cut(H, L0, air, unary_union([*others, *pieces]), law, float(grid),
                                pmin, airport, grow=False, unit_min=LEVEL_MIN_M2,
                                piece_min=LEVEL_MIN_M2)
            except GEOSException as exc:
                got, why = None, str(exc)
            else:
                why = "no level past the cut"
            if got is None:
                refused.append(f"{key} y {lv.y:+.2f} {lv.area_m2:g} m2: {why}")
                continue
            H, L, S = got
            pieces += [L, S]
            made.append((key, gid, lv, L, S))
        mine = [m for m in made if m[0] == key]
        if not mine:
            continue
        y0 = _root_level(c, ix, H, storey)
        k0 = _next_plane(key, [*lands, *(str(r.ref) for r in out)])
        tmpl = roots[key][0]
        regs = [_dc.replace(r, polygon=q) for r in roots[key]
                for q in nonempty_polygon_parts(valid_area(r.polygon.intersection(H)))]
        for n, (_k, g, lv, L, S) in enumerate(mine):
            ref = plane_ref(key, k0 + n)
            y_lo = round(lv.y - y0, 3)
            regs += [_dc.replace(tmpl, ref=ref, polygon=q) for q in nonempty_polygon_parts(L)]
            regs += [_dc.replace(tmpl, ref=ref + STRIP_SUFFIX, polygon=q)
                     for q in nonempty_polygon_parts(S)]
            lands[ref] = {"block": key, "y": y_lo, "deck": None, "kind": LOW_KIND,
                          "y_lo": y_lo, "y_hi": y_lo, "top_y": 0.0,
                          "area_m2": round(float(L.area), 1), "source": SOURCE,
                          "gid": int(g), "y_level": lv.y, "y_root": y0,
                          "witness": SOURCE}
        done[key] = regs
    if not done and not overlaps and not refused:
        return out
    cut = {id(r): k for k in done for r in roots[k]}
    res: list = []
    for r in out:
        k = cut.get(id(r))
        if k is not None:
            if done[k] is not None:
                res.extend(done[k])
                done[k] = None
            continue
        res.append(r)
    counts["low_level_underside"] = sum(1 for v in lands.values() if v.get("source") == SOURCE)
    counts["low_level_underside_list"] = "; ".join(
        f"{k} on {v['block']} g{v['gid']} y {v['y_level']:+.2f} (y_lo {v['y_lo']:+.2f}) "
        f"{v['area_m2']:g} m2" for k, v in sorted(lands.items()) if v.get("source") == SOURCE)
    counts["low_level_underside_overlaps"] = "; ".join(overlaps)
    counts["low_level_underside_refused"] = "; ".join(refused)
    if log:
        counts["low_level_underside_many"] = len(log)
    return res
