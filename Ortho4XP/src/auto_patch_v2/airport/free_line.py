"""WHICH LINE STANDS FREE: a fence or a hedge of a MIXED file told from a
building's wall (owner RULINGS 2026-12-01g, #2266; extends 2026-11-14a (2)).

``Part.line`` (10bb, ``line_object``) is a whole file's verdict, because one
component alone does not say whether it is a fence or a wall: LEMD's
buildings hold 4,207 line-shaped parts.  What stands BESIDE it does.  A wall
of a building has the building along it -- its roof over it, its other walls
and floors against it; a fence meets a building at its ends.  So a line part
stands FREE when at most half of it comes within ``open_frame_seat.TOUCH_M``
of a SOLID: a part ``[placement] chain_min_height_m`` tall, or standing over
its own ground (``[rebake] elevated_base_m``: a roof, a canopy, a deck), that
is no line part itself.

A FENCE LINE stands free whatever it runs along (owner RULINGS 2026-12-04d,
fences and walls are treated like tracks): a run of line parts LOWER THAN A
WALL (``[placement] chain_min_height_m``, the height :meth:`FreeLaw.solid`
reads a wall by), each within reach of the next, that spans a long
connector's length (``[placement] connector_span_m``, 12-04c), none of them
more than half UNDER a roof (a solid over its own ground whose outline
covers it).  A 0.7-0.9 m fence along a hangar's 11.5 m walls for 200-300 m
was read as that hangar's wall and seated rigid with it; a door or a trim
on a facade is no such run and stays its building's.  A roof ON a free
line still takes it into its group (#2377, ``stacked_contact``).

A free line also STANDS on its frame's ground (its lowest ``y`` within
``elevated_base_m`` of the zero, over and under: a railing on a deck is over
it, a trench wall and a sunken track are under it) and is no wider than the
touch reach itself (a road, a track or a deck, however long, is a surface).

A CLOSED WALL RING is a free line too (owner RULINGS 2026-12-02a (3): a
free-standing or compound wall is a fence): a ring of wall round open
ground, read where the caller can open the files (:func:`closed_wall_rings`).

Two readers: the footprint view (``footprint_view``: a free line is no node
and no link of a group) and the bend of a fence onto its ground
(``line_bend``)."""
from __future__ import annotations

import dataclasses as _dc
import functools as _ft
import typing as _t

import numpy as np

from . import line_object as _lo

__all__ = ["FreeLaw", "Solids", "free_line_pids", "closed_wall_rings", "polygons"]


@_dc.dataclass(frozen=True)
class FreeLaw:
    """The numbers the reading takes, each where it lives (module doc)."""

    line: _lo.LineLaw
    elevated_base_m: float
    walled_m: float
    run_m: float = 0.0

    def stands(self, p: _t.Any) -> bool:
        """Does the part stand on its frame's ground on its own feet?"""
        return (bool(getattr(p, "feet", ())) and not getattr(p, "scatter", False)
                and abs(float(getattr(p, "base_y", 0.0))) <= self.elevated_base_m)

    def solid(self, p: _t.Any) -> bool:
        """Is the part what a wall of a building has beside it?"""
        return (not p.line and not getattr(p, "scatter", False)
                and (float(getattr(p, "height_m", 0.0)) >= self.walled_m
                     or float(getattr(p, "base_y", 0.0)) > self.elevated_base_m))


@_ft.lru_cache(maxsize=1)
def free_law() -> FreeLaw:
    """The shared law's :class:`FreeLaw`."""
    from ..law import Law
    law = Law.load()
    st = law.tables.structures
    return FreeLaw(_lo.line_law(law), float(st.rebake.elevated_base_m),
                   float(st.placement.chain_min_height_m),
                   float(st.placement.connector_span_m))


class Solids:
    """The plan polygons (local metres) of what a wall has beside it, and
    how much of a line lies within reach of them."""

    def __init__(self, polys: _t.Sequence[_t.Any]) -> None:
        import shapely
        self._polys = list(polys)
        self._tree = shapely.STRtree(self._polys)

    def free(self, pts: np.ndarray, reach_m: float) -> bool:
        """Is at most half of the stations ``pts`` ``(n, 2)`` beside one?"""
        import shapely
        if not self._polys or not len(pts):
            return True
        hit = self._tree.query(shapely.points(pts), predicate="dwithin", distance=reach_m)[0]
        return 2 * len(set(hit.tolist())) <= len(pts)

    def over(self, shape: _t.Any) -> bool:
        """Does more than half of the outline ``shape`` lie under them?"""
        near = self._tree.query(shape, predicate="intersects").tolist() if self._polys else []
        if not near:
            return False
        from shapely.ops import unary_union
        under = unary_union([self._polys[k] for k in near])
        return 2.0 * float(shape.intersection(under).area) > float(shape.area)

    def free_shape(self, shape: _t.Any, reach_m: float) -> bool:
        """Is at most half of the outline ``shape`` beside one?"""
        near = self._tree.query(shape, predicate="dwithin", distance=reach_m).tolist()
        if not near:
            return True
        from shapely.ops import unary_union
        beside = unary_union([self._polys[k] for k in near]).buffer(reach_m)
        return 2.0 * float(shape.intersection(beside).area) <= float(shape.area)


def polygons(p: _t.Any, xy: _t.Callable) -> list:
    """The part's plan rings as valid polygons in ``xy``'s metres."""
    from shapely.geometry import Polygon
    out = []
    for rg in getattr(p, "rings", ()) or ():
        if len(rg) >= 3:
            g = Polygon([xy(la, lo) for la, lo in rg])
            g = g if g.is_valid else g.buffer(0.0)
            if not g.is_empty:
                out.append(g)
    return out


def _width_m(g: _t.Any) -> float:
    """The outline's area over its box's diagonal."""
    x0, y0, x1, y1 = g.bounds
    return float(g.area) / max(float(np.hypot(x1 - x0, y1 - y0)), 1e-9)


def free_line_pids(u: _t.Any, reach_m: float,
                   outlines: "_t.Callable[[_t.Any], list] | None" = None) -> frozenset[int]:
    """The part ids of the plan unit ``u`` that are FREE LINES: every part of
    a line file, and of a mixed one a standing part every ring of which is
    line-shaped (``line_object.is_line_outline``), no wider than ``reach_m``
    and stands free (module doc).  ``outlines`` serves a caller that holds
    the parts' ring polygons in metres already (``footprint_view``); by
    default they are read here, about the unit's anchor (:func:`polygons`)."""
    law = free_law()
    parts = [p for m in getattr(u, "members", ()) or () for p in getattr(m, "parts", ()) or ()]
    out = {p.pid for p in parts if getattr(p, "line", False)}
    if outlines is None:
        from .touch_graph import local_metres
        xy = local_metres(float(u.anchor[0]), float(u.anchor[1]))

        def outlines(p: _t.Any) -> list:
            return polygons(p, xy)
    cand = {}
    for p in parts:
        if p.pid in out or not law.stands(p) or not (
                0.0 < float(getattr(p, "height_m", 0.0) or 0.0) < law.line.line_object_max_h):
            continue
        gs = outlines(p)
        if gs and all(_lo.is_line_outline(g, float(p.height_m), law.line)
                      and _width_m(g) <= reach_m for g in gs):
            cand[p.pid] = gs
    heights = {p.pid: float(p.height_m) for p in parts if p.pid in cand}
    if cand:
        solids = Solids([g for p in parts if p.pid not in cand and law.solid(p)
                         for g in outlines(p)])
        # owner RULINGS 2026-12-04d: a FENCE LINE is free whatever it runs
        # along -- a low run a long connector's length, no roof over it
        roofs = Solids([g for p in parts if p.pid not in cand and law.solid(p)
                        and float(getattr(p, "base_y", 0.0)) > law.elevated_base_m
                        for g in outlines(p)])
        low = {q: gs for q, gs in cand.items() if heights[q] < law.walled_m
               and not any(roofs.over(g) for g in gs)}
        out.update(_fence_runs(low, reach_m, law.run_m))
        out.update(q for q, gs in cand.items()
                   if all(solids.free_shape(g, reach_m) for g in gs))
    return frozenset(out)


def _fence_runs(low: _t.Mapping[int, list], reach_m: float,
                run_m: float) -> set:
    """The ids in ``low`` (id -> outlines, local metres) whose run -- the
    outlines each within ``reach_m`` of the next -- spans ``run_m`` (the
    diagonal of its bounds); none where ``run_m`` is 0."""
    if run_m <= 0.0 or not low:
        return set()
    import shapely
    ids = [q for q, gs in low.items() for _g in gs]
    geoms = [g for gs in low.values() for g in gs]
    i, j = shapely.STRtree(geoms).query(geoms, predicate="dwithin", distance=reach_m)
    root = list(range(len(geoms)))

    def find(a: int) -> int:
        while root[a] != a:
            root[a] = root[root[a]]
            a = root[a]
        return a
    for a, b in zip(i.tolist(), j.tolist(), strict=True):
        root[find(a)] = find(b)
    first: dict[int, int] = {}
    for a, q in enumerate(ids):           # one part's outlines are one run
        root[find(a)] = find(first.setdefault(q, a))
    runs: dict[int, list[int]] = {}
    for a in range(len(geoms)):
        runs.setdefault(find(a), []).append(a)
    out: set = set()
    for members in runs.values():
        x0, y0, x1, y1 = shapely.total_bounds([geoms[a] for a in members])
        if float(np.hypot(x1 - x0, y1 - y0)) >= run_m:
            out.update(ids[a] for a in members)
    return out


def _rim_stations(g: _t.Any, step_m: float) -> np.ndarray:
    """Stations every ``step_m`` along the outline's outer rims."""
    import shapely
    rims = [g.exterior] if g.geom_type == "Polygon" else [q.exterior for q in g.geoms]
    return np.vstack([shapely.get_coordinates(shapely.segmentize(r, step_m))[:-1]
                      for r in rims])


def closed_wall_rings(parts: _t.Sequence[_t.Any], owners: _t.Sequence[_t.Any],
                      polys: np.ndarray, node: np.ndarray, solid: np.ndarray,
                      flaw: FreeLaw, reach_m: float,
                      shaped: "_t.Callable[[_t.Any, _t.Any], bool] | None") -> np.ndarray:
    """THE CLOSED WALL RINGS (owner RULINGS 2026-12-02a (3): a free-standing
    or compound wall is a fence): of ``parts`` (each with its member in
    ``owners`` and its plan outline in ``polys``, one metre frame), the
    ringed standing ``node`` parts under the line height whose surface
    (``Part.area_m2``) is less than the ground their outline surely encloses
    (the outline less ``contact.OUTWARD_TOL_MAX_M``: a frame round open
    ground), whose own triangles are line-shaped (``shaped``,
    ``line_object.is_line_shaped``: a canopy on posts is not) and which
    stand free of the ``solid`` parts along at least half their rim
    (:meth:`Solids.free`).  A part read by its box encloses nothing it can
    show (a turned sign's box is mostly air); with no ``shaped`` nothing is
    a ring.  One mask over ``parts``."""
    import shapely

    from .contact import OUTWARD_TOL_MAX_M
    out = np.zeros(len(parts), dtype=bool)
    cand = [i for i, p in enumerate(parts)
            if node[i] and getattr(p, "rings", ()) and not p.line and flaw.stands(p)
            and 0.0 < float(getattr(p, "height_m", 0.0) or 0.0) < flaw.line.line_object_max_h]
    if not cand or shaped is None:
        return out
    # the ground the outline surely encloses: an outline is grown outward
    # by at most OUTWARD_TOL_MAX_M
    inner = shapely.area(shapely.buffer(polys[cand], -OUTWARD_TOL_MAX_M))
    cand = [i for i, a in zip(cand, inner, strict=False) if float(parts[i].area_m2) < float(a)
            and shaped(owners[i], parts[i])]
    sol = np.nonzero(solid)[0]
    tree = shapely.STRtree(polys[sol]) if len(sol) else None
    for i in cand:
        near = [] if tree is None else [
            int(sol[k]) for k in tree.query(polys[i], predicate="dwithin", distance=reach_m)
            if sol[k] != i]
        out[i] = not near or Solids(list(polys[near])).free(
            _rim_stations(polys[i], reach_m), reach_m)
    return out
