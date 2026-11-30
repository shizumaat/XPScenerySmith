"""THE SPAN UNDER A PACK BRIDGE IS THE ROAD'S OPEN CUT (owner RULINGS
2026-11-20o, ELLX #2194; extends 2026-10-26k / Q155).

Owner 2026-11-20T19:16Z, "Yes": over a pack bridge's deck footprint the
runway graded strip yields to the mapped road cut beneath; the deck is the
surface there and the road follows the lidar.

A mapped bore both of whose mouths one pack ENTRANCE object pins
(``Tunnel.portal`` with ``portal_floor``: ``trench_objects.mouth_portals``)
is a road passing under that object -- a bridge the pack drew over its own
cut, never a bored tunnel under covered ground.  The stretch between the two
mouths' caps, the corridor's own width either side of it, is
:func:`pinned_spans`' keep-out: the zone bands stop at it as they stop at
a corridor (``planar.zones``), so the ground under the deck is the survey's.
MEASURED ELLX: the runway 06/24 zone-2 strip held the motorway under the
pack bridge 3.0-3.6 m (median) over the lidar road.

THE DECK IS READ, NEVER ASSUMED (#2348): the ruling's footprint is the pack
bridge's DECK, so the pack's solids -- whichever placements carry them --
must stand over the span, half of it at least (``walled_pit._in_pit``'s
half).  One resource that carries both headwalls of a BORED tunnel and
nothing between is no bridge: the ground there is the airside's, and the
runway's strip runs on over the bore to the mouths.  MEASURED ELLX: the span
0.90 under the deck's own two placements (``Bridge_2.002`` / ``.003``; the
pinning ``Bridge_2.004`` covers 0.02 of it) -- kept.  GEML ``GEML_Misc2.obj``
(four headwalls and two retaining walls of one exported scene): 0.02 and 0.08
over bores -319 and -32, 147 m and 230 m of runway 15/33's strip cut open.
NZWN ``Tunnel.obj``: 0.10, ground 7 m over a road at 3 m.

Nothing here names an airport, a pack or a resource.
"""
from __future__ import annotations

import typing as _t

from shapely.geometry import LineString, Polygon

__all__ = ["pinned_spans"]


#: the least share of a decked span the pack's solids stand over
_DECKED_SHARE = 0.5


def pinned_spans(tunnels: _t.Iterable[_t.Any], over: _t.Callable[[Polygon], _t.Any]
                 ) -> list[Polygon]:
    """The covered stretch of every bore one pack object pins at both
    mouths and the pack decks (module doc), as polygons in the airport
    frame; ``over(span)`` is the part of it the pack's solids stand over
    (``trench_objects.solids_over``)."""
    by: dict[tuple, list] = {}
    for t in tunnels:
        if (getattr(t, "portal", "") and getattr(t, "portal_floor", False)
                and getattr(t, "cap_centre", None)):
            by.setdefault((str(t.portal), tuple(sorted(t.ways))), []).append(t)
    out: list[Polygon] = []
    for _key, ts in sorted(by.items()):
        if len(ts) != 2:
            continue
        a, b = ts
        line = LineString([tuple(a.cap_centre), tuple(b.cap_centre)])
        if line.length <= 0.0:
            continue
        half = max(float(a.half_width_m), float(b.half_width_m))
        g = line.buffer(half, cap_style="flat")
        if not g.is_empty and over(g).area >= _DECKED_SHARE * g.area:
            out.append(g)
    return out
