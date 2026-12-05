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

THE SLICES FOLLOW THE GROUP'S OWN FOOTPRINT, NOT THE PAD OUTLINE (owner
answer Q1 to stage S2, 2026-12-04; 12-04b (1), 12-04f (1)): a group's
contact cells standing on no region (no pad, no base region, no airside --
MEASURED KATL Terminal F: its road decks and garage at -8 and -11 m lie
almost wholly outside its layout pad, 29k m2 against 39 cells inside) join
the cells of the group's NEAREST root pad (:func:`_free_cells`).  A lower
level's cells beyond the root's regions are its slice too
(:func:`_beyond`): closed by ``pad_frontage_m``, kept a riser's width off
every other region and level, ``pad_frontage_m`` off the airside and off the
retaining walls' footprints (``Airport.wall_shade``), each piece of
``LEVEL_MIN_M2`` or more, with a riser strip ``#strip`` along the regions
it faces.  The slice anchors to its own side of the object (12-04f (2)).
Its pieces beyond the pad are recorded (:data:`BEYOND_RINGS`) so the stand
line's plateau never reads them as the block's outline: a groundside level
never re-shapes the airside (MEASURED KMCI, C7: the retired extension's
pieces grew ``building28``'s outline 7.9k m2, moved a 270 m2 apron face
out of its plateau and 660 airside vertices up to 0.04 m).

THE READER IS THE ONLY LEVEL SOURCE (12-04k (2)/(3), stage S2): the old
lower-level sources are removed, so a level is read and cut wherever the
root's cells stand; a region a kept job registered on the block (a covered
cut, a ramp landing, an upper level) lies outside the root's own faces and
``level_cut`` keeps the slice a riser off it.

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

__all__ = ["BEYOND_RINGS", "slice_pads"]
#: the landing record's key holding a slice's pieces BEYOND its root pad
#: (frame xy rings): the airside never reads them as the block's outline
#: (``planar/pad_cut.plateau_cut``, airside is king)
BEYOND_RINGS = "beyond_rings"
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


def _free_cells(contacts: _t.Mapping[int, _t.Any], taken: _t.Sequence, roots: _t.Sequence,
                owners: _t.Sequence["int | None"]) -> dict[int, dict[int, np.ndarray]]:
    """``root index -> gid -> indices of the group's FREE cells``: its
    contact cells on none of the polygons ``taken`` (every region and the
    airside), each given to the nearest root (``roots``) the group owns
    (``owners``, per root) -- the group's footprint beyond its pads (module
    doc)."""
    import shapely
    tree = STRtree(list(taken)) if taken else None
    out: dict[int, dict[int, np.ndarray]] = {}
    for gid in sorted(set(o for o in owners if o is not None)):
        mine = [i for i, o in enumerate(owners) if o == gid]
        c = contacts.get(gid)
        if c is None or not len(c.e) or not mine:
            continue
        pts = shapely.points(c.e, c.n)
        free = np.ones(len(c.e), dtype=bool)
        if tree is not None:
            free[np.unique(tree.query(pts, predicate="within")[0])] = False
        ix = np.nonzero(free)[0]
        if not len(ix):
            continue
        near = STRtree([roots[i] for i in mine]).query_nearest(pts[ix], all_matches=False)
        for k in np.unique(near[1]):
            out.setdefault(mine[int(k)], {})[gid] = ix[near[0][near[1] == k]]
    return out


def _beyond(L0, own, keep, air, shade, near: float, w: float, pmin: float):
    """``(level, strip)``: the level region ``L0`` beyond the root's own
    regions ``own`` (module doc) -- closed by ``near``, ``w`` off the
    regions ``keep``, ``near`` off the airside ``air`` and the walls'
    ``shade``, pieces of ``pmin`` or more -- and its riser strip along
    ``keep`` (``w`` wide, on no region)."""
    E = valid_area(L0.buffer(near, join_style=2).buffer(-near, join_style=2))
    E = valid_area(E.difference(own))
    if E.is_empty:
        return Polygon(), Polygon()
    off = [keep.buffer(w, join_style=2), air.buffer(near, join_style=2), shade]
    E = valid_area(E.difference(valid_area(unary_union([g for g in off if not g.is_empty]))))
    E = valid_area(unary_union([q for q in nonempty_polygon_parts(E) if q.area >= pmin]))
    if E.is_empty:
        return E, Polygon()
    S = valid_area(E.buffer(w, join_style=2).intersection(keep.buffer(1.5 * w, join_style=2)))
    S = valid_area(S.difference(unary_union([E, keep, own, air, shade])))
    return E, S


class _Cut:
    """The cutting of one root pad at its lower levels (module doc, 3.):
    inside the root by ``low_level.level_cut``, beyond it by
    :func:`_beyond`; every region, the airside and the base regions read
    once for the whole pass (``ext`` the pieces cut beyond so far)."""

    def __init__(self, law, grid: float, airport, regs: list, tree, air: list, air_tree,
                 ground: list, ground_tree) -> None:
        from ..law.tables import design as design_law
        self.law, self.grid, self.airport = law, float(grid), airport
        self.regs, self.tree, self.air, self.air_tree = regs, tree, air, air_tree
        self.ground, self.ground_tree = ground, ground_tree
        self.pmin = float(law.tables.structures.building_pad.min_area_m2)
        self.near = float(design_law(law).pad_frontage_m)
        self.w = max(float(law.tables.emit.identity.min_distinct_spacing_m), 2.0 * self.grid)
        ws = getattr(airport, "wall_shade", None)
        self.shade = valid_area(ws) if ws is not None and not ws.is_empty else Polygon()
        self.ext: list = []

    def _near(self, G, own: set, pad: "_t.Any | None" = None) -> list:
        """The regions (not ``own``) and the base regions (less ``pad``) near ``G``."""
        out = [self.regs[int(j)].polygon for j in self.tree.query(G, predicate="intersects")
               if id(self.regs[int(j)]) not in own]
        if self.ground_tree is not None:
            out += [q for j in self.ground_tree.query(G, predicate="intersects")
                    for q in [valid_area(self.ground[int(j)].difference(pad)) if pad is not None
                              else self.ground[int(j)]] if not q.is_empty]
        return out + [q for q in self.ext if q.intersects(G)]

    def _air(self, G):
        if self.air_tree is None:
            return Polygon()
        return unary_union([self.air[int(j)] for j in self.air_tree.query(
            G, predicate="intersects")]) or Polygon()

    def root(self, key: str, regs: list, P, lows: list, area0: dict, refused: list
             ) -> tuple[_t.Any, list]:
        """``(H, [(level, L, S, E, SE)])``: the root ``P``'s block left and
        each lower level's slice inside it (``L`` / strip ``S``) and beyond
        it (``E`` / strip ``SE``), largest level first."""
        from ..airport.underside_levels import LEVEL_MIN_M2
        from .low_level import level_cut
        own = {id(r) for r in regs}
        others = self._near(P.buffer(1.0), own, P)
        air = self._air(P.buffer(50.0))
        H, pieces, mine = P, [], []
        for lv in sorted(lows, key=lambda lv: -lv.area_m2):
            L0 = area0[id(lv)]
            try:
                got = level_cut(H, L0, air, unary_union([*others, *pieces]), self.law,
                                self.grid, self.pmin, self.airport, grow=False,
                                unit_min=LEVEL_MIN_M2, piece_min=LEVEL_MIN_M2)
                if got is not None:
                    H, L, S = got
                else:
                    L = S = Polygon()
                G = L0.buffer(self.near + self.w)
                keep = valid_area(unary_union([*self._near(G, own), H, *pieces]))
                E, SE = _beyond(L0, P, keep, self._air(G), self.shade, self.near, self.w,
                                LEVEL_MIN_M2)
            except GEOSException as exc:
                refused.append(f"{key} y {lv.y:+.2f} {lv.area_m2:g} m2: {exc}")
                continue
            if L.is_empty and E.is_empty:
                refused.append(f"{key} y {lv.y:+.2f} {lv.area_m2:g} m2: no level past the cut")
                continue
            pieces += [L, S, E, SE]
            self.ext += [g for g in (E, SE) if not g.is_empty]
            mine.append((lv, L, S, E, SE))
        return H, mine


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
        SOURCE,
        flat_levels,
        group_contacts,
        map_groups,
    )
    from .low_level import LOW_KIND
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
    storey = storey_m(law)
    air_tree = STRtree(list(air_polys)) if air_polys else None
    all_regs = [r for r in out if r.polygon is not None]
    all_tree = STRtree([r.polygon for r in all_regs])
    ground = [g for g in ground if g is not None and not g.is_empty]
    ground_tree = STRtree(ground) if ground else None
    ix0 = np.zeros(0, dtype=np.int64)
    owners = [None if not over.get(i) else
              (lambda g, ix: g if len(ix) >= OWN_CELLS_MIN else None)(
                  *max(over[i].items(), key=lambda kv: (len(kv[1]), -kv[0])))
              for i in range(len(keys))]
    free = _free_cells(contacts, [*(r.polygon for r in all_regs), *air_polys, *ground],
                       full, owners)
    cut = _Cut(law, float(grid), airport, all_regs, all_tree, list(air_polys), air_tree,
               ground, ground_tree)
    done: dict[str, list] = {}
    made, refused, log = [], [], []
    for i, key in enumerate(keys):
        gid = owners[i]
        if gid is None:
            continue
        c = contacts[gid]
        ix = np.unique(np.concatenate([over[i][gid], free.get(i, {}).get(gid, ix0)]))
        lows = [lv for lv in flat_levels(c.take(ix), slope_max=slope, split_m=split, log=log)
                if lv.y <= -split + 1e-9]
        if not lows:
            continue
        P = valid_area(unary_union([r.polygon for r in roots[key]]))
        lows = _under_root(lows, c, ix, P, split, storey)
        if not lows:
            continue
        area0 = {id(lv): _cell_area(c.take(ix), lv.cells) for lv in lows}
        H, mine = cut.root(key, roots[key], P, lows, area0, refused)
        if not mine:
            continue
        made += mine
        y0 = _root_level(c, ix, H, storey)
        k0 = _next_plane(key, [*lands, *(str(r.ref) for r in out)])
        tmpl = roots[key][0]
        regs = [_dc.replace(r, polygon=q) for r in roots[key]
                for q in nonempty_polygon_parts(valid_area(r.polygon.intersection(H)))]
        for n, (lv, L, S, E, SE) in enumerate(mine):
            ref = plane_ref(key, k0 + n)
            y_lo = round(lv.y - y0, 3)
            regs += [_dc.replace(tmpl, ref=ref, polygon=q) for g in (L, E)
                     for q in nonempty_polygon_parts(g)]
            regs += [_dc.replace(tmpl, ref=ref + STRIP_SUFFIX, polygon=q) for g in (S, SE)
                     for q in nonempty_polygon_parts(g)]
            lands[ref] = {"block": key, "y": y_lo, "deck": None, "kind": LOW_KIND,
                          "y_lo": y_lo, "y_hi": y_lo, "top_y": 0.0,
                          "area_m2": round(float(L.area + E.area), 1),
                          "beyond_m2": round(float(E.area), 1), "source": SOURCE,
                          BEYOND_RINGS: [[(round(x, 3), round(y, 3)) for x, y in q.exterior.coords]
                                         for q in nonempty_polygon_parts(E)],
                          "gid": int(gid), "y_level": lv.y, "y_root": y0,
                          "witness": SOURCE}
        done[key] = regs
    if not done and not refused:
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
        f"{v['area_m2']:g} m2" + (f" ({v['beyond_m2']:g} beyond the pad)"
                                  if v.get("beyond_m2") else "")
        for k, v in sorted(lands.items()) if v.get("source") == SOURCE)
    counts["low_level_underside_refused"] = "; ".join(refused)
    if log:
        counts["low_level_underside_many"] = len(log)
    return res
