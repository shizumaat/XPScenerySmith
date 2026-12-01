"""NO DRAPED ROW STANDS ON A WALL'S RISE (#2356; spec ``wall-cut-20261201.md``
section 4 row 21): the terrain of a walled cut climbs its whole drop between
LOW and HIGH, so a row X-Plane drapes there is drawn anywhere between floor
and ground.  A body or a row anchored on a rise, or within ``2 s`` of it (``s``
the tile DSF's vertex cell diagonal), is written ``OBJECT_MSL`` at the height
its plan read.  The rises are the emitted rings' (``graded.json``, the welded
ones), only of the cuts the surface names walled (``emit/wall_weld``).
Nothing here names an airport or a resource.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import typing as _t

import shapely
from shapely.geometry import Polygon
from shapely.ops import unary_union

from ..geom.dsf_cell import cell_diagonal_m
from .drawn_anchor import _old_row

__all__ = ["WALLED_KEY", "rises_from_graded_doc", "bodies_off_rise", "rise_rows"]

#: the graded surface's provenance key: ``[[floor ref, wall ref, floor face
#: ids, rim breakline ids, rises], ...]`` of the cuts welded to their walls
#: (``emit/wall_weld``, the writer)
WALLED_KEY = "walled_cuts"
_M = 111320.0


@_dc.dataclass(frozen=True)
class _Rises:
    """The rises of one surface, grown by ``2 s``, in metres about an origin."""

    lat: float
    lon: float
    area: _t.Any

    def holds(self, lat: float, lon: float) -> bool:
        x, y = _local(self.lat, self.lon, lat, lon)
        return bool(shapely.intersects_xy(self.area, x, y))


def _local(lat0: float, lon0: float, lat: float, lon: float) -> tuple[float, float]:
    return (lon - lon0) * _M * math.cos(math.radians(lat0)), (lat - lat0) * _M


def rises_from_graded_doc(d: _t.Mapping[str, _t.Any]) -> "_Rises | None":
    """The rises of a parsed ``<ICAO>.graded.json``; ``None`` without a
    walled cut."""
    cuts = (d.get("provenance") or {}).get(WALLED_KEY) or ()
    if not cuts:
        return None
    ll = {v[0]: (float(v[1]), float(v[2])) for v in d["vertices"]}
    lat0, lon0 = d["frame"]["origin"]

    def ring(ids) -> Polygon:
        pts = [_local(lat0, lon0, *ll[i]) for i in ids if i in ll]
        return Polygon(pts).buffer(0.0) if len(pts) >= 3 else Polygon()
    out = []
    for _floor, _wall, floors, rims, rises in cuts:
        if rises:
            out += [Polygon([_local(lat0, lon0, *q) for q in r]).buffer(0.0) for r in rises]
            continue
        rim = unary_union([ring(b["vertices"]) for b in d["breaklines"] if b["id"] in set(rims)])
        low = unary_union([ring(f["ring"]) for f in d["faces"] if f["id"] in set(floors)])
        out.append(rim.difference(low))
    area = unary_union(out).buffer(2.0 * cell_diagonal_m(lat0))
    shapely.prepare(area)
    return _Rises(float(lat0), float(lon0), area)


def bodies_off_rise(record: _t.Any, rises: "_Rises | None", surface: _t.Any) -> _t.Any:
    """``record`` (``placement_record.Split``) with every body anchored on a
    rise seated by its row, at the height its anchor drew its zero at."""
    if rises is None:
        return record
    out = []
    for b in record.bodies:
        z = None if getattr(b, "msl_z", None) is not None \
            or not rises.holds(b.anchor.lat, b.anchor.lon) else _old_row(b, surface)
        out.append(b if z is None else _dc.replace(b, msl_z=z))
    return _dc.replace(record, bodies=tuple(out)) if out != list(record.bodies) else record


def rise_rows(dump: _t.Any, rises: "_Rises | None", surface: _t.Callable,
              taken: _t.Collection[int]) -> tuple:
    """The :class:`~model.placement.MslSeat` of every draped row of ``dump``
    (not ``taken`` by another seat) anchored on a rise."""
    if rises is None:
        return ()
    from ..model.placement import MslSeat
    out = []
    for i, row in enumerate(getattr(dump, "placements", ()) or ()):
        if i in taken or not rises.holds(float(row.lat), float(row.lon)):
            continue
        z = surface(float(row.lat), float(row.lon))
        if z is None:
            continue
        lift = float(row.elevation or 0.0) if row.kind == "OBJECT_AGL" else 0.0
        out.append(MslSeat(i, str(row.def_path), float(row.lon), float(row.lat),
                           float(row.heading_deg), float(z) + lift, "rise"))
    return tuple(out)
