"""THE GROUND PAST A UNIT'S RETAINING WALL IS ONE FLAT LEVEL (#2279; owner
2026-11-26: "everything past the retaining wall is at the upper groundside
level"; 2026-11-29T15:48Z: "Everything north-west of that wall is one level
up, the objects there all sit flat on the ground terrain at that upper
level. No tunnels and no trenches").

Classify reads the wall (``airport/level_wall``) and publishes the level on
the unit's landside lot (``classify/storey_edge.STOREY_LEVEL_KEY`` /
``STOREY_BASE_KEY``: the storeys' plan beyond the wall and its authored
base).  Read here, for the planar stage:

* :func:`upper_levels` -- the levels off the cells, and
  :func:`on_upper_level` -- A LEVEL'S GROUND IS NEVER CUT UNLESS AN OBJECT
  REACHES BELOW THAT LEVEL: a hard deck of the unit standing over the level
  whose frame bottoms no more than ``floor_sunken_min_m`` under its base is
  no bridge (``planar/deck_bridge``).  MEASURED PHLI:
  ``terminal-tiki-walls.obj`` (``dsf:obj7663``) stands from +4.1 m, the
  level's own base, and its deck had a walled floor cut 5.0 m under it;
* :func:`past_the_wall` -- a held pad of the unit with less than a pad's
  worth of itself on the airside floor is the upper level WHOLE, a landing
  of the unit's main block at the storey's rise (``z_D + rise``), never at
  its own airside seat.  A pad keeping a block on the floor is split at the
  wall (``planar/low_level.plan_up``)."""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

from shapely.ops import unary_union

from ..law.tables import role_side
from .kerb_frontage import rings_union

__all__ = ["level_block", "off_floor", "on_upper_level", "past_the_wall",
           "past_wall", "unit_blocks", "upper_levels"]


class _UpperLevel(_t.NamedTuple):
    """One unit's level past its retaining wall: its plan, its authored base,
    the unit's placement ids and the depth an object must reach under it."""

    plan: _t.Any
    base_y: float
    members: frozenset
    sunken_m: float


class _PastWall(_t.NamedTuple):
    """The airside floor of the units whose pack draws the wall, and the
    levels past it: ``(plan, rise, the units standing on it)`` each."""

    floor: _t.Any
    levels: tuple


def past_wall(cells) -> "_PastWall | None":
    """The units' floors and levels on either side of their retaining walls
    (the lots carrying a level), or ``None`` where no cell carries one."""
    from ..classify.storey_edge import (
        STOREY_LEVEL_KEY,
        STOREY_PLAN_KEY,
        STOREY_UNIT_KEY,
        STOREY_Y_KEY,
    )
    lots = [c for c in cells if (c.evidence or {}).get(STOREY_LEVEL_KEY)
            and STOREY_Y_KEY in c.evidence]
    if not lots:
        return None
    return _PastWall(unary_union([rings_union(c.evidence[STOREY_PLAN_KEY]) for c in lots]),
                    tuple((rings_union(c.evidence[STOREY_LEVEL_KEY]),
                           float(c.evidence[STOREY_Y_KEY]),
                           tuple(int(u) for u in c.evidence.get(STOREY_UNIT_KEY, ())))
                          for c in lots))


def off_floor(regions: list, past: "_PastWall | None", law, grid: float) -> list:
    """The base ``regions`` with every groundside pavement cut back a
    riser's width off the floor of a unit whose pack draws the wall: the
    level's lots end at the wall, whatever pad rim standing in it they were
    welded to (MEASURED PHLI: ``building11``'s rim runs 0.0-0.9 m past the
    wall's airside face, and the lot welded to it was held 4.1 m down)."""
    if past is None:
        return regions
    w = max(float(law.tables.emit.identity.min_distinct_spacing_m), 2.0 * float(grid))
    wall = past.floor.buffer(w, join_style=2)
    return [r if r.polygon is None or role_side(law, r.role) != "groundside"
            or not any(g.intersects(r.polygon) for g, _y, _u in past.levels)
            else _dc.replace(r, polygon=r.polygon.difference(wall)) for r in regions]


def upper_levels(cells, airport, law) -> list[_UpperLevel]:
    """The levels past a retaining wall (module docstring)."""
    from ..classify.storey_edge import STOREY_BASE_KEY, STOREY_LEVEL_KEY, STOREY_UNIT_KEY
    part = getattr(airport, "partition", None)
    out = []
    for c in cells:
        ev = c.evidence or {}
        if part is None or not ev.get(STOREY_LEVEL_KEY) or STOREY_BASE_KEY not in ev:
            continue
        ids = frozenset(str(m.id) for u in ev.get(STOREY_UNIT_KEY, ())
                        for m in part.units[int(u)].members)
        out.append(_UpperLevel(rings_union(ev[STOREY_LEVEL_KEY]), float(ev[STOREY_BASE_KEY]), ids,
                              float(law.tables.structures.tunnel.object.floor_sunken_min_m)))
    return out


def on_upper_level(levels: _t.Sequence[_UpperLevel], oid, piece, bottom_y: float) -> str:
    """Why the deck piece of placement ``oid`` whose frame bottoms at
    ``bottom_y`` cuts nothing (module docstring), or ``""``."""
    for lv in levels:
        if str(oid) in lv.members and lv.plan.intersects(piece) \
                and bottom_y > lv.base_y - lv.sunken_m:
            return (f"it stands on its unit's upper level (base {lv.base_y:+.2f}, its frame "
                    f"reaches {bottom_y:+.2f}): no object reaches below that level, "
                    f"nothing is cut (#2279)")
    return ""


def past_the_wall(pads: _t.Mapping[str, _t.Any], done: _t.Mapping, past: _PastWall,
                  airport, law, grid: float, reg, air_of: _t.Callable) -> dict[str, tuple]:
    """``{pad ref: (its upper region, its riser, its landing record)}`` of
    every pad past the wall (module docstring), held or not (the pavement
    it fronted may be the unit's landside now), a part's centre on it or
    not (PHLI ``building18``: a kerb slab's wing).  The level keeps a riser
    off the airside (``air_of(P)``) and the floor; two pads past the wall
    stand on one level and may touch."""
    w = max(float(law.tables.emit.identity.min_distinct_spacing_m), 2.0 * float(grid))
    pmin = float(law.tables.structures.building_pad.min_area_m2)
    main = unit_blocks(pads, past, airport, law, reg)
    out: dict[str, tuple] = {}
    for ref, P in sorted(pads.items()):
        on = [(y, us) for g, y, us in past.levels if g.intersection(P).area >= 0.5 * P.area]
        if ref in done or not on or P.intersection(past.floor).area >= pmin:
            continue                      # split already (a lower level), or a floor pad
        block = level_block(main, [us for _y, us in on])
        U = P.difference(unary_union([air_of(P), past.floor]).buffer(w, join_style=2))
        if block is None or U.is_empty:
            continue
        out[ref] = (U, P.difference(U),
                    {"block": block, "y": round(min(y for y, _us in on), 3),
                     "area_m2": round(U.area, 1), "past_wall": ref})
    return out


def unit_blocks(pads: _t.Mapping[str, _t.Any], past: _PastWall, airport, law, reg) -> list:
    """``[(-area, pad ref, unit index)]``: the held pads standing on a
    unit's airside floor (at least a pad's worth of it), the candidates for
    the block a level past the wall hangs on."""
    from .low_level import unit_share
    pmin = float(law.tables.structures.building_pad.min_area_m2)
    to_xy = airport.frame.entry()
    return [(-P.area, k, unit_share(P, airport, to_xy)[0]) for k, P in sorted(pads.items())
            if k in reg.held and P.intersection(past.floor).area >= pmin]


def level_block(main: _t.Sequence[tuple], units: _t.Sequence[_t.Collection]) -> "str | None":
    """THE LEVEL PAST THE WALL HANGS ON ITS UNIT'S MAIN BLOCK (owner RULINGS
    2026-12-01i (3): "the terminal should definitely stay a single object
    group"): the largest of ``main`` (:func:`unit_blocks`) whose unit stands
    on one of the levels ``units`` name, whichever pad holds the piece --
    the pad wholly past the wall and the pad split at it alike.  MEASURED
    PHLI under X-Plane's metre scale (#2356): ``building16`` came out
    straddling the wall (648 m2 on the floor), its upper piece hung on its
    own 648 m2 block and tilted 4.0 m against the apron's rows."""
    blocks = [m for m in main if any(m[2] in us for us in units)]
    return min(blocks)[1] if blocks else None
