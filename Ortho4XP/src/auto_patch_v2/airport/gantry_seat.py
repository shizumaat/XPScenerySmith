"""A SUNK GANTRY OFF A RUNWAY END IS LEVEL WITH IT (RULINGS
2026-11-30b / 30c, #2243): an ``OBJECT_AGL`` structure sunk into falling
ground is seated by its TOP BEAM plane -- the highest of its planes that
carries the pack's rows (its lights), found by ``ground_frame_riders``' own reading -- at the solved
runway-end elevation; the rows on it ride it unchanged to each other.  Its
witnesses: the lift is negative; both ends of its PLAN AXIS (the long axis
of its geometry's plan box, never the row heading) lie on the extended
centreline (``centreline_seat.on_extended_centreline``) and the
axis runs along it; it is OPEN in plan (its shadow covers less than half
its plan box: a frame, not a building); and it carries rows.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import os
import typing as _t

from .centreline_seat import CENTRELINE_END, _local, on_extended_centreline

__all__ = ["gantry_seats", "without_rows"]

#: a plan shadow covering at least this share of its plan box is a building
_OPEN_FRACTION = 0.5


def _plan(frames: _t.Sequence[_t.Any]) -> "tuple[tuple, _t.Any, _t.Any] | None":
    """``(the plan box's long axis as two (lat, lon) ends, the box, the
    geometry's plan triangles)`` of one family's frames."""
    import numpy as np
    import shapely

    from ..model.frame import rotated_rectangle
    from .anchor_rule import _m_per_deg
    la, lo = frames[0].lat, frames[0].lon
    shadow = []
    for f in frames:
        h = math.radians(f.heading_deg)
        x, z = f.deck.tris[:, :, 0], f.deck.tris[:, :, 2]
        shadow.append(np.stack([x * math.cos(h) - z * math.sin(h),
                                -x * math.sin(h) - z * math.cos(h)], axis=-1))
    tris = shapely.polygons(np.concatenate(shadow))
    tris = tris[shapely.area(tris) > 1e-6]
    if not tris.size:
        return None
    box = rotated_rectangle(shapely.multipolygons(tris))
    if box.geom_type != "Polygon":
        return None
    c = [np.array(q) for q in list(box.exterior.coords)[:4]]
    if math.dist(c[0], c[1]) < math.dist(c[1], c[2]):
        c = c[1:] + c[:1]                       # c0-c1 and c2-c3 are the long sides
    ml, mo = _m_per_deg(la)
    ends = tuple((la + float(m[1]) / ml, lo + float(m[0]) / mo)
                 for m in ((c[0] + c[3]) / 2.0, (c[1] + c[2]) / 2.0))
    return ends, box, tris


def _is_open(box: _t.Any, tris: _t.Any) -> bool:
    """Does the plan shadow leave the plan box open (a frame, no building)?"""
    import shapely
    return bool(shapely.unary_union(tris).area < _OPEN_FRACTION * box.area)


def _end_of(axis: tuple, runway_ends: _t.Sequence[_t.Mapping], reach_m: float,
            heading_tol_deg: float) -> "_t.Mapping | None":
    """The nearest runway end whose extended centreline carries both ends
    of ``axis``, along it."""
    (la0, lo0), (la1, lo1) = axis
    e, n = _local(la0, lo0, la1, lo1)
    heading = math.degrees(math.atan2(e, n))
    hits = []
    for end in runway_ends:
        s = [on_extended_centreline(end, la, lo, heading, reach_m, heading_tol_deg)
             for la, lo in axis]
        if None not in s:
            hits.append((min(s), end))
    return min(hits, key=lambda h: h[0])[1] if hits else None


def _top_plane(ref: float, frames: _t.Sequence[_t.Any], lights: _t.Sequence[_t.Any],
               surface: _t.Callable, contact_m: float, law: _t.Any) -> "float | None":
    """The highest authored ``y`` of the family carrying one of ``lights``
    at the family's authored zero (``ground_frame_riders``); ``None`` where
    it carries none."""
    from . import ground_frame_riders as _gf
    over = []
    for p in lights:
        hits = _gf._surfaces(frames, float(p.lat), float(p.lon))
        if hits:
            over.append((float(p.elevation), surface(float(p.lat), float(p.lon)), hits))
    zf = _gf._family_zero(ref, over, contact_m, law) if over else None
    if zf is None:
        return None
    on = [_gf._stands(h, e - zf, contact_m, contact_m, law.under_m) for e, _g, h in over]
    return max((s[0] for s in on if s is not None), default=None)


def gantry_seats(dump: _t.Any, surface: _t.Callable, pack_root: str,
                 runway_ends: _t.Sequence[_t.Mapping], *, reach_m: float,
                 heading_tol_deg: float, contact_m: float, law: _t.Any,
                 skip: _t.AbstractSet[int] = frozenset(),
                 authored: _t.Sequence[tuple] = ()) -> tuple:
    """The ``MslSeat`` of every row of a SUNK GANTRY (module docstring):
    its zero puts its top beam plane at the runway end's design surface.
    ``contact_m`` / ``law`` are ``ground_frame_riders``' (either unset
    disarms); ``skip`` the rows whose authored seat is kept."""
    from ..model.placement import KIND_MSL, MslSeat
    from .ground_frame_riders import _family_frames
    rows = list(getattr(dump, "placements", ()) or ())
    if (not runway_ends or reach_m <= 0.0 or contact_m <= 0.0 or law is None
            or law.tol_m <= 0.0 or not pack_root):
        return ()
    sunk: dict[tuple, list[int]] = {}
    for i, p in enumerate(rows):
        if (p.kind == "OBJECT_AGL" and float(p.elevation or 0.0) < 0.0 and i not in skip
                and any(abs(a) < reach_m * 2.0 and abs(b) < reach_m * 2.0 for a, b in
                        (_local(e["lat"], e["lon"], float(p.lat), float(p.lon))
                         for e in runway_ends))):
            sunk.setdefault((float(p.lat), float(p.lon), float(p.elevation)), []).append(i)
    lights: "list | None" = None
    out: list = []
    for idx in sunk.values():
        for ref, frames in _family_frames([rows[i] for i in idx], pack_root, {},
                                          surface, authored).values():
            plan = _plan(frames)
            end = None if plan is None else _end_of(plan[0], runway_ends, reach_m,
                                                    heading_tol_deg)
            if end is None or not _is_open(*plan[1:]):
                continue
            z = surface(float(end["lat"]), float(end["lon"]))
            if z is None:
                continue
            if lights is None:          # the rows that ride: deck_riders_of_pack's
                lights = [p for p in rows if p.kind == KIND_MSL and p.elevation is not None
                          and not os.path.isfile(os.path.join(pack_root, p.def_path))]
            top = _top_plane(ref, frames, lights, surface, contact_m, law)
            if top is None:
                continue
            out += [MslSeat(i, rows[i].def_path, float(rows[i].lon), float(rows[i].lat),
                            float(rows[i].heading_deg), float(z) - top, CENTRELINE_END)
                    for i in idx]
    return tuple(out)


def without_rows(ss: _t.Any, rows: _t.AbstractSet[int]) -> _t.Any:
    """The split set with ``rows`` taken out of its cuts and its keeps:
    they are seated whole, by their row."""
    if not rows:
        return ss
    return _dc.replace(
        ss, splits=tuple(s for s in ss.splits if s.index not in rows),
        kept=tuple(k for k in ss.kept if k.index not in rows),
        whole=tuple(s for s in ss.whole if s.index not in rows))
