"""AN APPROACH-LIGHT SET ON A RUNWAY'S EXTENDED CENTRELINE IS SEATED AT THE
RUNWAY END (owner RULINGS 2026-11-10i, #1977 item 2; narrows owner Q54
of 2026-10-20 for this class).

Owner Q54 keeps an ORIGIN-BUILT ``OBJECT_MSL`` set — one whose geometry
reaches below its origin (``msl_feet``: "the author built that model
around its origin") — on the on-ground conversion: X-Plane drapes its
origin on the mesh.  An approach-lighting structure built off a runway
end over falling ground (KCRW 23: piers standing in the valley, the light
plane at the runway's height) is such a set, and the drape at its origin
(the valley floor 27 m past the end) buries its light plane metres deep.

So a converted origin-built set whose ORIGIN stands on a runway's
extended centreline BEYOND ITS END, heading along it, is seated by its
ROW with its origin — its light plane — at the SOLVED runway-end
elevation (the design surface at the end point).  The witnesses, each a
reading of the geometry and the runway, none an airport (RULINGS
2026-10-05e):

* ORIGIN-BUILT: some member's static geometry reaches more than ``tol_m``
  below its origin (``msl_feet``'s guard), every member readable;
* ON THE EXTENDED CENTRELINE: the origin lies past the end along the
  runway's axis, at most ``runway_ends.approach_reach_m`` beyond it, and
  within the runway's half width of the axis;
* HEADING ALONG IT: the row's heading agrees with the runway's axis (either
  way) within ``runway_ends.peer_parallel_deg``.

A SUNK GANTRY (RULINGS 2026-11-30b / 30c, #2243; :func:`gantry_seats`): an
``OBJECT_AGL`` structure sunk into falling ground is seated by its TOP BEAM
plane -- the highest of its planes that carries the pack's rows (its
lights), found by ``ground_frame_riders``' own reading -- at the solved
runway-end elevation; the rows on it ride it unchanged to each other.  Its
witnesses: the lift is negative; both ends of its PLAN AXIS (the long axis
of its geometry's plan box, never the row heading) lie on the extended
centreline as above and the axis runs along it; it is OPEN in plan (its
shadow covers less than half its plan box: a frame, not a building); and it
carries rows.

The runway ends ride the graded surface's provenance
(:func:`runway_ends_ll`), so the object stage reads them with the surface.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import os
import typing as _t

__all__ = ["CENTRELINE_END", "runway_ends_ll", "bounds_with_ends",
           "on_extended_centreline", "centreline_seats", "gantry_seats", "without_rows"]

#: the ``MslSeat.why`` of :func:`centreline_seats`
CENTRELINE_END = "centreline_end"


def runway_ends_ll(airport: _t.Any) -> list[dict[str, _t.Any]]:
    """The graded surface's ``runway_ends`` key: one record per runway end,
    ``{runway, end, lat, lon, far_lat, far_lon, half_width_m}`` — the end
    point, the runway's other end (the axis) and its half width."""
    out = []
    for rw in getattr(airport, "runways", ()) or ():
        ends = tuple(getattr(rw, "ends", ()) or ())
        if len(ends) != 2:
            continue
        hw = 0.5 * float(getattr(rw, "width_m", 0.0) or 0.0)
        for e, far in ((ends[0], ends[1]), (ends[1], ends[0])):
            out.append({"runway": str(rw.id), "end": str(e.name),
                        "lat": float(e.ll[0]), "lon": float(e.ll[1]),
                        "far_lat": float(far.ll[0]), "far_lon": float(far.ll[1]),
                        "half_width_m": hw})
    return out


def bounds_with_ends(bounds: tuple[float, float, float, float],
                     runway_ends: _t.Sequence[_t.Mapping[str, _t.Any]]
                     ) -> tuple[float, float, float, float]:
    """``(min_lon, min_lat, max_lon, max_lat)`` widened to every runway end
    point (the placement stage's mesh sampler must reach the end the set
    is seated at); an empty ``bounds`` (all zero) is replaced."""
    lons = [float(e["lon"]) for e in runway_ends]
    lats = [float(e["lat"]) for e in runway_ends]
    if not lons:
        return bounds
    if any(bounds):
        lons += [bounds[0], bounds[2]]
        lats += [bounds[1], bounds[3]]
    return (min(lons), min(lats), max(lons), max(lats))


def _local(lat0: float, lon0: float, lat: float, lon: float) -> tuple[float, float]:
    """``(east, north)`` metres of ``(lat, lon)`` from ``(lat0, lon0)``."""
    from .anchor_rule import _m_per_deg
    ml, mo = _m_per_deg(lat0)
    return (lon - lon0) * mo, (lat - lat0) * ml


def on_extended_centreline(end: _t.Mapping[str, _t.Any], lat: float, lon: float,
                           heading_deg: float, reach_m: float,
                           heading_tol_deg: float) -> "float | None":
    """How far beyond ``end`` the point stands on its runway's extended
    centreline, heading along it; ``None`` where it does not."""
    ax, ay = _local(end["lat"], end["lon"], end["far_lat"], end["far_lon"])
    d = math.hypot(ax, ay)
    if d <= 0.0:
        return None
    ux, uy = -ax / d, -ay / d                      # outward, away from the runway
    px, py = _local(end["lat"], end["lon"], lat, lon)
    s, t = px * ux + py * uy, px * uy - py * ux
    if not (0.0 < s <= reach_m) or abs(t) > float(end["half_width_m"]):
        return None
    axis = math.degrees(math.atan2(ux, uy))       # compass bearing
    off = abs((float(heading_deg) - axis + 90.0) % 180.0 - 90.0)
    return s if off <= heading_tol_deg else None


def centreline_seats(dump: _t.Any, conversions: _t.Sequence[_t.Any],
                     surface: _t.Callable[[float, float], "float | None"],
                     pack_root: str, runway_ends: _t.Sequence[_t.Mapping], *,
                     reach_m: float, heading_tol_deg: float, tol_m: float,
                     counts: "dict[str, int] | None" = None) -> tuple[tuple, tuple]:
    """``(msl seats, conversions left)``: each converted origin-built
    ``OBJECT_MSL`` set on a runway's extended centreline (the module
    docstring) seated with its origin at that runway end's design-surface
    elevation; every other conversion returned as it was."""
    from ..model.placement import KIND_MSL, MslSeat
    from .msl_feet import _feet_reader, origin_of_row
    c = counts if counts is not None else {}
    rows = list(getattr(dump, "placements", ()) or ())
    if not runway_ends or reach_m <= 0.0:
        return (), tuple(conversions)
    sets: dict[tuple, list] = {}
    for cv in conversions:
        if cv.kind_before == KIND_MSL and 0 <= cv.index < len(rows):
            sets.setdefault(origin_of_row(rows[cv.index]), []).append(cv)
    feet = _feet_reader(pack_root, tol_m)
    seats: list = []
    for members in sets.values():
        f = [feet(m.resource) for m in members]
        if any(x is None for x in f) or min(float(x[:, 1].min()) for x in f) >= -tol_m:
            continue                                # not origin-built: msl_feet's
        p = rows[members[0].index]
        hits = [(s, e) for e in runway_ends
                for s in (on_extended_centreline(e, float(p.lat), float(p.lon),
                                                 float(p.heading_deg), reach_m,
                                                 heading_tol_deg),) if s is not None]
        if not hits:
            continue
        end = min(hits, key=lambda h: h[0])[1]
        z = surface(float(end["lat"]), float(end["lon"]))
        if z is None:
            c["centreline_end_off_sheet"] = c.get("centreline_end_off_sheet", 0) + 1
            continue
        c["centreline_end_sets"] = c.get("centreline_end_sets", 0) + 1
        seats += [MslSeat(m.index, m.resource, float(rows[m.index].lon),
                          float(rows[m.index].lat), float(rows[m.index].heading_deg),
                          float(z), CENTRELINE_END) for m in members]
    moved = {s.index for s in seats}
    c["centreline_end_seated"] = c.get("centreline_end_seated", 0) + len(seats)
    return tuple(seats), tuple(cv for cv in conversions if cv.index not in moved)


#: a plan shadow covering at least this share of its plan box is a building
_OPEN_FRACTION = 0.5


def _plan(frames: _t.Sequence[_t.Any]) -> "tuple[tuple, _t.Any, _t.Any] | None":
    """``(the plan box's long axis as two (lat, lon) ends, the box, the
    geometry's plan triangles)`` of one family's frames."""
    import numpy as np
    import shapely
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
    box = shapely.minimum_rotated_rectangle(shapely.multipolygons(tris))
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
