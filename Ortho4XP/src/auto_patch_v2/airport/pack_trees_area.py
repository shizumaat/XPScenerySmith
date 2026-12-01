"""POLYGONS TOO SMALL FOR THE REPLACEMENT'S SPACING (issue #2250).

A pack author may draw a wood as one small polygon per clump of trees
(LGKR's landmark pack: 1.8 million squares of 36-200 m2, 2 m spacing),
where X-Plane 12's ``lib/g8`` forests space their trees 10-20 m apart.  At
the polygon's own density such a square holds less than ONE tree of the
replacement, where the author's file plants many: renamed, the wood
vanishes or thins to nothing.  How X-Plane rounds a fraction of a tree is
not documented, so the pack's own file is kept rather than guessed at: a
definition MOST of whose area polygons -- of those its own file plants a
tree in -- hold less than one tree of the target keeps its own.

A polygon's plants are its area over the ``SPACING`` cell, times its
density (the parameter over 255).  Line and point forests (parameter 256
and up) plant along edges and at vertices and are no witness.  Any pack.
"""
from __future__ import annotations

import math
import typing as _t

from .pack_art import _lines
from .pack_trees_density import LINE_FOREST

__all__ = ["too_small_for"]

_M_PER_DEG = 111_320.0
#: one definition's ``(own cell m2 | None, target cell m2)``
Cells = tuple["float | None", float]


def _ring_area(ring: _t.Sequence[tuple[float, float]]) -> float:
    """m2 of a ``(lon, lat)`` ring."""
    lo0, la0 = ring[0]
    twice = 0.0
    for (ax, ay), (bx, by) in zip(ring, (*ring[1:], ring[0]), strict=True):
        twice += (ax - lo0) * (by - la0) - (bx - lo0) * (ay - la0)
    return abs(twice) / 2 * _M_PER_DEG ** 2 * math.cos(math.radians(la0))


def _area_polygons(source: str | _t.Iterable[str], wanted: _t.Container[int]
                   ) -> _t.Iterator[tuple[int, float]]:
    """``(definition, full-density m2)`` of each area polygon of a
    ``wanted`` definition: the outer winding less its holes, times the
    density."""
    rings: list[list[tuple[float, float]]] = []
    index, param, inside = -1, 0, False
    for raw in _lines(source):
        if raw.startswith("POLYGON_POINT"):
            if inside and rings:
                tok = raw.split(None, 3)
                rings[-1].append((float(tok[1]), float(tok[2])))
        elif raw.startswith("BEGIN_POLYGON"):
            tok = raw.split(None, 3)
            index, param = int(tok[1]), int(tok[2])
            inside, rings = index in wanted and param < LINE_FOREST, []
        elif not inside:
            continue
        elif raw.startswith("BEGIN_WINDING"):
            rings.append([])
        elif raw.startswith("END_POLYGON"):
            areas = [_ring_area(r) for r in rings if len(r) >= 3]
            if areas:
                yield index, max(0.0, areas[0] - sum(areas[1:])) * param / 255.0
            inside = False


def too_small_for(source: str | _t.Iterable[str],
                  cells: _t.Mapping[int, Cells],
                  uses: _t.Mapping[int, int]) -> frozenset[int]:
    """The definitions of ``cells`` that keep their own file (module doc)
    in the dump ``source`` (a path, or its rows); ``uses`` counts each
    one's polygons, so the read stops once every answer is known."""
    planted, lost = dict.fromkeys(cells, 0), dict.fromkeys(cells, 0)
    open_ = set(cells)
    if not open_:
        return frozenset()
    for i, area in _area_polygons(source, open_):
        own, target = cells[i]
        if own is not None and area < own:
            continue
        planted[i] += 1
        lost[i] += area < target
        if 2 * lost[i] > uses.get(i, 0):
            open_.discard(i)
            if not open_:
                break
    return frozenset(i for i in cells if 2 * lost[i] > planted[i])
