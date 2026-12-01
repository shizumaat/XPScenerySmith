"""THE ROAD OUT OF A BORE'S MOUTH IS NEVER RAISED TO A BUILDING'S PERIMETER
(#2363 R1 (b); RULINGS 2026-11-25m (2): the perimeter matches the
SURROUNDING terrain).

A mapped road that leaves a bore's mouth runs in a cut: its ground is the
road's, below the buildings on either bank by the author's design.  The
perimeter grade's reach (``unit_perimeter.REACH_M``) is wider than that
cut, so a building on the bank raised the road's bed at the mouth (RJTT,
the motorway out of the taxiway bore: +3.0 m under one cargo hall's and
+3.7 m under the next's reach).

THE HOLD (:func:`with_holds`): each mouth road (:func:`mouth_roads`) is
sampled every :data:`STEP_M`; a sample the perimeters' own field would
raise more than ``unit_perimeter.GAP_M`` is a HOLD point of the perimeter
that raises it, carrying the road's half width.  The grade never RAISES a
posting within that half width and one posting of it
(``unit_perimeter.field``); lowering stands.  A road at the perimeter's
own level carries no hold point and nothing changes there.

Nothing here names a pack, an object or an airport."""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

import numpy as np
from shapely.geometry import LineString

from . import unit_perimeter as _up
from .deck_signature import is_tunnel_way
from .road_ways import ribbon_half_width_m, road_ways

__all__ = ["STEP_M", "mouth_roads", "with_holds"]

#: the spacing of a mouth road's samples (m): under a raster posting
STEP_M = 5.0


def _key(p: _t.Sequence[float]) -> tuple[float, float]:
    return round(float(p[0]), 2), round(float(p[1]), 2)


def mouth_roads(osm_ways: _t.Iterable[_t.Any], law: _t.Any
                ) -> list[tuple[LineString, float]]:
    """``(centreline, half width)`` (frame metres) of every mapped at-grade
    road (``road_ways``) holding an END node of a bore: the ways that carry
    it out of its mouths."""
    ways = list(osm_ways or ())
    admitted = tuple(law.tables.structures.tunnel.admitted_values)
    ends = {_key(w.points[k]) for w in ways for k in (0, -1)
            if len(w.points) >= 2 and (w.tags or {}).get("highway")
            and is_tunnel_way(w.tags or {}, admitted)}
    return [(line, float(ribbon_half_width_m(w.tags, law))) for w, line in road_ways(ways)
            if any(_key(p) in ends for p in line.coords)] if ends else []


def _samples(roads: _t.Sequence[tuple[LineString, float]]
             ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(x, y, half)`` of the roads' samples, :data:`STEP_M` apart."""
    out = []
    for line, half in roads:
        n = max(1, int(np.ceil(line.length / STEP_M)))
        for k in range(n + 1):
            q = line.interpolate(k * line.length / n)
            out.append((q.x, q.y, half))
    a = np.asarray(out, float).reshape(-1, 3)
    return a[:, 0], a[:, 1], a[:, 2]


def with_holds(pers: _t.Sequence[_up.Perimeter], roads: _t.Sequence[tuple[LineString, float]],
               ground: _t.Callable, shoulder_m: float) -> list[_up.Perimeter]:
    """``pers`` with their hold points (module doc); ``ground(x, y)`` our
    DEM at frame points, ``shoulder_m`` the raster's shoulder."""
    pers = list(pers)
    if not pers or not roads:
        return pers
    x, y, half = _samples(roads)
    g = np.asarray(ground(x, y), float)
    ix = _up.Index(pers)
    raised, which, _d = _up.field(pers, x, y, g, shoulder_m, index=ix)
    hit = (which >= 0) & (raised - g > _up.GAP_M)
    owner = np.where(hit, ix.owner[np.maximum(which, 0)] if len(ix.owner) else -1, -1)
    for i in sorted(set(owner[hit].tolist())):
        k = owner == i
        pers[i] = _dc.replace(pers[i], hold_e=x[k], hold_n=y[k], hold_half=half[k])
    return pers
