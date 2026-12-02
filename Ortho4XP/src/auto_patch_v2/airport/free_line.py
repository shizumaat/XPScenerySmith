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

A free line also STANDS on its frame's ground (its lowest ``y`` within
``elevated_base_m`` of the zero, over and under: a railing on a deck is over
it, a trench wall and a sunken track are under it) and is no wider than the
touch reach itself (a road, a track or a deck, however long, is a surface).

Two readers: the links of a frame's units (``open_frame_seat``: a free line
is no node and lends no box) and the bend of a fence onto its ground
(``line_bend``)."""
from __future__ import annotations

import dataclasses as _dc
import functools as _ft
import typing as _t

import numpy as np

from . import line_object as _lo

__all__ = ["FreeLaw", "Solids", "free_line_pids", "polygons"]


@_dc.dataclass(frozen=True)
class FreeLaw:
    """The numbers the reading takes, each where it lives (module doc)."""

    line: _lo.LineLaw
    elevated_base_m: float
    walled_m: float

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
                   float(st.placement.chain_min_height_m))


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
    if cand:
        solids = Solids([g for p in parts if p.pid not in cand and law.solid(p)
                         for g in outlines(p)])
        out.update(q for q, gs in cand.items()
                   if all(solids.free_shape(g, reach_m) for g in gs))
    return frozenset(out)
