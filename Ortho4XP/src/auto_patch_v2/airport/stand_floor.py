"""THE FLOOR A UNIT STANDS ON UNDER ITS WALLS (#2376, owner sim read of
1.0.608: PHLI's helicopter stood half underground).

``footprint_unit._wall_base`` seats a unit by its WALLS (owner RULINGS
2026-10-22b): the median authored ``y`` of the feet of its parts at least
``chain_min_height_m`` tall.  On a vehicle the tall part is its BODY, and
the body stands on short parts under it -- skids, struts, wheels -- that
are not walls: the walls' feet then read the belly (``y`` +1.2 m on the
MH-65) and the zero buries the skids that much.

The rule: the walls' base never stands ABOVE the lowest ground-contact
foot of a SHORTER part standing under a wall (inside a walled part's plan
box, in the same authored frame) -- what stands under the walls is what the
walls stand on.  The walls' own feet keep their median (a wall's feet are
its base).  A foot authored BELOW its frame's ground (``y`` under
``-tol_m``: a sump, a stair well, a basement) is the author's underground
and never lowers the base; a building whose walls stand on its own slab
is unchanged (the slab's feet are the walls' feet).  Nothing here names an
airport, a pack or a resource.
"""
from __future__ import annotations

import typing as _t

__all__ = ["floor_under_walls"]


def _inside(la: float, lo: float, box: _t.Sequence[float]) -> bool:
    return box[0] <= la <= box[2] and box[1] <= lo <= box[3]


def floor_under_walls(pids: _t.Iterable[int], parts: _t.Mapping[int, _t.Any],
                      wall_min_m: float, tol_m: float,
                      frame_of: "_t.Mapping[int, tuple] | None" = None
                      ) -> "float | None":
    """The lowest authored ``y`` (at or above ``-tol_m``) of a ground-contact
    foot of a non-line part of ``pids`` under ``wall_min_m`` tall standing
    inside a WALLED part's plan box of the same frame (module doc); ``None``
    with no walled part or no such foot."""
    mine = [parts[q] for q in pids if q in parts and not getattr(parts[q], "line", False)]
    walls = [p for p in mine
             if float(getattr(p, "height_m", 0.0) or 0.0) >= wall_min_m
             and getattr(p, "box", None)]
    if not walls:
        return None

    def frame(p: _t.Any) -> _t.Any:
        return None if frame_of is None else frame_of.get(p.pid)
    low: "float | None" = None
    for p in mine:
        if float(getattr(p, "height_m", 0.0) or 0.0) >= wall_min_m:
            continue
        boxes = [w.box for w in walls if frame(w) == frame(p)]
        if not boxes:
            continue
        for f in getattr(p, "feet", ()) or ():
            y = float(f[2])
            if y < -tol_m or (low is not None and y >= low):
                continue
            if any(_inside(float(f[0]), float(f[1]), b) for b in boxes):
                low = y
    return low
