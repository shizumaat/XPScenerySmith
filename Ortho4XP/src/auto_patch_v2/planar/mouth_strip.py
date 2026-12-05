"""THE STRIP TO A HUNG MOUTH'S BACK IS ONE GROUND (owner RULINGS
2026-11-30h (1): "I would expect the adjacent ground shape in the patch to
run uninterrupted through there and weld to the back of the tunnel mouth
objects").

The zones stand off a road (``[zones] groundside_cutback_m``) and the strip
between is left to the mesh, which reads the DEM there: behind a tunnel
mouth that DEM is the cutting's own slope, 2-4 m under the strip and the
road either side of it (GEML -32 south: 2.7 m of it between road -1274 and
the zone, both at 39.6, the DEM 37.1).  Within the reach a hung mouth's back
is welded over (``planar/entrance_skirt.back_road_zone``) such a strip -- no
wider than twice ``[tunnel.object] entrance_skirt_m``, between a zone band
and a road or the back itself -- is graded ground of its own, sharing both
sides' vertices.  Nothing here names a pack or an airport.
"""
from __future__ import annotations

import typing as _t

import shapely

from ..geom.fixed_overlay import canonical_union, fixed_difference, is_hairline

__all__ = ["mouth_strips", "MOUTH_STRIP_PREFIX"]

#: the ref head of a mouth strip (an adjacent-ground piece, no zone class)
MOUTH_STRIP_PREFIX = "adjacent_ground:mouth:"


def mouth_strips(back_zone, half_m: float, zones: _t.Sequence, roads: _t.Sequence,
                 taken: _t.Sequence, hairline_m: float) -> list[tuple[str, _t.Any]]:
    """``(ref, polygon)`` per strip of ``back_zone`` between a polygon of
    ``zones`` and one of ``roads`` (module doc): the closing by ``half_m`` of
    both, less every polygon of ``taken`` (the zones, the cells, the
    keep-outs)."""
    if back_zone is None or back_zone.is_empty:
        return []
    z, r = (canonical_union([g for g in gs if g.intersects(back_zone)])
            for gs in (zones, roads))
    if z is None or r is None or z.is_empty or r.is_empty:
        return []
    closed = canonical_union([z, r]).buffer(half_m, join_style="mitre", mitre_limit=2.0).buffer(
        -half_m, join_style="mitre", mitre_limit=2.0).intersection(back_zone)
    gap = fixed_difference(closed, canonical_union([g for g in taken if g.intersects(back_zone)]))
    out: list[tuple[str, _t.Any]] = []
    for part in shapely.get_parts(gap):
        if part.geom_type == "Polygon" and part.area >= 1.0 and not is_hairline(part, hairline_m) \
                and part.distance(z) <= hairline_m and part.distance(r) <= hairline_m:
            out.append((f"{MOUTH_STRIP_PREFIX}{len(out)}", part))
    return out
