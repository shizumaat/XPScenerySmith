"""A WALLED PLATE CAPS A RUNWAY'S SAFETY AREA — the recognition (owner
RULINGS 2026-10-27t / 2026-10-27u, #1201; spec
``docs/specs/walled-plate-rsa-spec.md`` §3).

Owner, #1201: the runway-end retaining walls "are built to cap the runway
end safety area with a road running by their foot, and their top should be
flush with the runway safety area terrain.  They should be recognized by
shape, position, and surrounding features".  A pack placement (its origin
set taken whole) is a RUNWAY-END WALLED PLATE of a runway end when its
static solid, placed, shows all four witnesses (numbers: ``structures.toml
[walled_plate]``):

1. A PLATE — the largest-area ``bin_m`` bin of near-horizontal faces
   (``[bridge] deck_plate_normal_y_min``) carries ``min_area_m2``;
2. POSITION — its INNER EDGE (the plate boundary nearest the runway, one
   station every ``station_m`` across the axis) lies, as a median over the
   safety area's width, at ``[min_s_share x L, L + max_s_beyond_m]`` past
   the end (L the safety area's length, ``tables.runway_safety_area_
   length_m``), and the plate covers ``min_cover`` of that width
   (``tables.zone2_half_width_m`` either side);
3. SHAPE — steep faces (|n_y| < ``wall_normal_y_max``) at its OUTER edge
   reach ``wall_min_height_m`` or more under the plate at ``min_cover`` of
   its covered stations; the wall's height ``h`` is their median depth;
4. SURROUNDINGS — the DEM steps down across the outer edge (``step_inside_m``
   inside the inner edge against ``step_beyond_m`` past the outer one) by
   ``[step_min_share x h, h + foot_tol_m]``: lower ground stands at the foot,
   and a top seated on the safety area leaves no foot floating (27u).

Geometry and position only — no name, no airport (RULINGS 2026-10-05e).
:func:`mark` stamps the record on every placement of the origin set and takes
them out of the readings another law owns: the MSL guard's on-ground
conversion (2026-10-20s, ``origin_built``), the deck verdict (a walled plate
is not a deck candidate), and the below-grade and basin readings (the plate
has its own ground law).  KSEA (#1201): 16R, 16C and 16L are admitted.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import typing as _t

import numpy as np

from ..geom.place_matrix import place
from ..law import Law
from ..law.reference_code import runway_status
from ..law.tables import runway_safety_area_length_m, zone2_half_width_m
from ..model.walled_plate import WalledPlate

__all__ = ["recognise", "mark", "plates_of", "log_line", "JOINT_KEY", "declare_joints",
           "body_plan"]


class _End(_t.NamedTuple):
    runway: str
    index: int
    name: str
    xy: tuple[float, float]
    u: tuple[float, float]           # outward along the axis
    L: float                         # the safety area's length
    hw: float                        # its half width
    paved: float = 0.0               # the end's blast pad / overrun past it (m)
    pave_hw: float = 0.0             # the runway's half width (m)


def _ends(airport, law: Law) -> list[_End]:
    out = []
    for rw in getattr(airport, "runways", ()) or ():
        a, b = rw.ends[0].xy, rw.ends[1].xy
        d = math.hypot(b[0] - a[0], b[1] - a[1])
        if d <= 0.0:
            continue
        st = runway_status(rw)
        L = float(runway_safety_area_length_m(law, rw.code_number, rw.code_letter, st))
        hw = float(zone2_half_width_m(law, "runway", rw.code_number, rw.code_letter, st) or 0.0)
        if L <= 0.0 or hw <= 0.0:
            continue
        ux, uy = (b[0] - a[0]) / d, (b[1] - a[1]) / d
        phw = 0.5 * float(getattr(rw, "width_m", 0.0) or 0.0)
        out.append(_End(rw.id, 0, rw.ends[0].name, a, (-ux, -uy), L, hw,
                        float(getattr(rw.ends[0], "overrun_m", 0.0) or 0.0), phw))
        out.append(_End(rw.id, 1, rw.ends[1].name, b, (ux, uy), L, hw,
                        float(getattr(rw.ends[1], "overrun_m", 0.0) or 0.0), phw))
    return out


def _st(e: _End, x, y):
    """``(s, t)``: metres past the end along the axis, metres right of it."""
    dx, dy = x - e.xy[0], y - e.xy[1]
    return dx * e.u[0] + dy * e.u[1], dx * e.u[1] - dy * e.u[0]


def _xy(e: _End, s: float, t: float) -> tuple[float, float]:
    return (e.xy[0] + e.u[0] * s + e.u[1] * t, e.xy[1] + e.u[1] * s - e.u[0] * t)


def _window(e: _End, wl) -> _t.Any:
    """The plan region an inner edge may stand in (witness 2, either
    reading: at the safety area's end, or at the paved end —
    ``pavement_end_plate``)."""
    from shapely.geometry import Polygon
    s0 = min(wl.min_s_share * e.L, -wl.pavement_end_reach_m)
    s1 = e.L + wl.max_s_beyond_m
    return Polygon([_xy(e, s0, -e.hw), _xy(e, s1, -e.hw), _xy(e, s1, e.hw), _xy(e, s0, e.hw)])


def _placed_tris(o, g) -> np.ndarray:
    """``(m, 3, 3)`` frame ``(x, y, authored height)`` of the static solid."""
    tris = g.solid
    if g.animated.shape[0]:
        tris = tris[~g.animated]
    v = g.vertices[tris]                                   # (m, 3, 3): x, y, z
    X, Y = place(o.xy, float(o.heading_deg), v[:, :, 0], v[:, :, 2])
    return np.stack([X, Y, v[:, :, 1]], axis=2)


class Faces(_t.NamedTuple):
    """A placement's static solid read against one runway end: the placed
    triangles ``P`` (frame x, y, authored height), their ``(s, t)`` corners,
    |n_y|, area, and centroid ``s`` / ``t`` / height; ``ok`` the non-degenerate."""
    P: np.ndarray
    S: np.ndarray
    T: np.ndarray
    ok: np.ndarray
    ny: np.ndarray
    area: np.ndarray
    sc: np.ndarray
    tc: np.ndarray
    yc: np.ndarray


def faces(o, g, e: _End) -> "Faces | None":
    """:class:`Faces` of ``o`` (geometry ``g``) against end ``e``; ``None``
    when it has no static solid."""
    P = _placed_tris(o, g)
    if not P.shape[0]:
        return None
    S, T = _st(e, P[:, :, 0], P[:, :, 1])
    n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    nn = np.linalg.norm(n, axis=1)
    ok = nn > 1e-9
    ny = np.where(ok, np.abs(n[:, 2]) / np.maximum(nn, 1e-12), 0.0)
    return Faces(P, S, T, ok, ny, 0.5 * nn, S.mean(axis=1), T.mean(axis=1),
                 P[:, :, 2].mean(axis=1))


def _read(o, g, e: _End, dem, law: Law) -> "WalledPlate | None":
    """The four witnesses for one placement against one runway end."""
    from shapely.geometry import LineString, Polygon
    from shapely.ops import unary_union

    from .dem import dem_z_many
    wl = law.tables.structures.walled_plate
    f = faces(o, g, e)
    if f is None:
        return None
    P, S, T, ok, ny, area, sc, tc, yc = f
    near = ok & (sc > wl.min_s_share * e.L - 100.0) & \
        (sc < e.L + wl.max_s_beyond_m + 150.0) & (np.abs(tc) < e.hw + 150.0)
    flat = near & (ny >= float(law.tables.structures.bridge.deck_plate_normal_y_min))
    if not flat.any():
        return None
    # witness 1: the plate
    yb = np.round(yc[flat] / wl.bin_m) * wl.bin_m
    levels, inv = np.unique(yb, return_inverse=True)
    per = np.bincount(inv, weights=area[flat])
    best = int(np.argmax(per))
    if per[best] < wl.min_area_m2:
        return None
    sel = np.flatnonzero(flat)[inv == best]
    w = area[sel]
    order = np.argsort(yc[sel])
    cum = np.cumsum(w[order])
    plate_y = float(yc[sel][order][int(np.searchsorted(cum, 0.5 * cum[-1]))])
    tri = [Polygon(P[k, :, :2]) for k in sel]
    foot = unary_union([p for p in tri if p.is_valid and p.area > 0.0])
    foot = foot.buffer(1.0).buffer(-1.0)
    if foot.is_empty:
        return None
    # the stations across the axis: the plate's inner and outer edge
    fs = np.asarray([_st(e, x, y) for x, y in _coords(foot)])
    t0, t1 = float(fs[:, 1].min()), float(fs[:, 1].max())
    s_far = e.L + wl.max_s_beyond_m + 400.0
    rows = []
    for t in np.arange(math.floor(t0 / wl.station_m) * wl.station_m, t1 + 1e-9, wl.station_m):
        cut = foot.intersection(LineString([_xy(e, -50.0, t), _xy(e, s_far, t)]))
        if cut.is_empty:
            continue
        ss = [_st(e, x, y)[0] for x, y in _coords(cut)]
        rows.append((float(t), min(ss), max(ss)))
    across = [r for r in rows if abs(r[0]) <= e.hw]
    n_across = int(2.0 * e.hw // wl.station_m) + 1
    if len(across) < wl.min_cover * n_across:
        return None
    # witness 2: the position of the inner edge
    inner_s = float(np.median([r[1] for r in across]))
    if not (wl.min_s_share * e.L <= inner_s <= e.L + wl.max_s_beyond_m):
        return None
    # witness 3: the outer wall
    # a wall face is one large quad across the plate: a station reads every
    # steep triangle whose plan extent spans it at the outer edge
    steep = near & (ny < wl.wall_normal_y_max)
    t_lo, t_hi = T[steep].min(axis=1), T[steep].max(axis=1)
    s_lo, s_hi = S[steep].min(axis=1), S[steep].max(axis=1)
    y_lo = P[steep][:, :, 2].min(axis=1)
    half = 0.5 * wl.station_m
    depth = []
    for t, s_in, s_out in across:
        m = (t_lo <= t + half) & (t_hi >= t - half) & \
            (s_hi >= s_out - 3.0) & (s_lo <= s_out + 15.0)
        depth.append(plate_y - float(y_lo[m].min()) if m.any() else 0.0)
    walled = [(r, d) for r, d in zip(across, depth, strict=True) if d >= wl.wall_min_height_m]
    if len(walled) < wl.min_cover * len(across):
        return None
    h = float(np.median([d for _r, d in walled]))
    # witness 4: lower ground at the foot
    up = [_xy(e, r[1] - wl.step_inside_m, r[0]) for r, _d in walled]
    dn = [_xy(e, r[2] + wl.step_beyond_m, r[0]) for r, _d in walled]
    zu = dem_z_many(dem, np.array([p[0] for p in up]), np.array([p[1] for p in up]))
    zd = dem_z_many(dem, np.array([p[0] for p in dn]), np.array([p[1] for p in dn]))
    dz = zu - zd
    dz = dz[np.isfinite(dz)]
    if not dz.size:
        return None
    step = float(np.median(dz))
    if not (wl.step_min_share * h <= step <= h + wl.foot_tol_m):
        return None
    big = max(getattr(foot, "geoms", [foot]), key=lambda p: p.area)
    return WalledPlate(
        ids=(o.id,), runway=e.runway, end=e.index, plate_y=plate_y, inner_s=inner_s,
        stations=tuple(_xy(e, r[1] - wl.station_inset_m, r[0]) for r in across),
        inner=tuple(_xy(e, r[1], r[0]) for r in rows),
        outer=tuple(_xy(e, r[2], r[0]) for r in rows),
        footprint=tuple((float(x), float(y)) for x, y in big.exterior.coords),
        height_m=h, step_m=step, end_name=e.name)


def _coords(g) -> list[tuple[float, float]]:
    import shapely
    return [(float(x), float(y)) for x, y in shapely.get_coordinates(g)]


def recognise(airport, objects: _t.Sequence[_t.Any], cache, law: Law
              ) -> tuple[WalledPlate, ...]:
    """Every runway-end walled plate among ``objects`` (``obj8.PlacedObject``,
    read on ``cache``), each with its origin set's ids (module docstring)."""
    from . import pavement_end_plate as _pavement_end
    from .msl_feet import origin_key
    from .obj8 import is_stock_library_resource
    wl = law.tables.structures.walled_plate
    dem = getattr(airport, "dem", None)
    if not wl.enabled or dem is None:
        return ()
    ends = _ends(airport, law)
    if not ends:
        return ()
    wins = [(e, _window(e, wl)) for e in ends]
    found: list[WalledPlate] = []
    for o in objects:
        box = getattr(o, "plan_bbox", None)
        if o.resolved is None or box is None or is_stock_library_resource(o.path):
            continue
        hits = [e for e, w in wins if box.intersects(w)]
        if not hits:
            continue
        g = cache.geometry(o.resolved)
        if g is None or not g.solid.shape[0]:
            continue
        for e in hits:
            rec = _read(o, g, e, dem, law) or _pavement_end.read(o, g, e, dem, law)
            if rec is not None:
                found.append(rec)
                break
    if not found:
        return ()
    by_key: dict[tuple, list[str]] = {}
    for o in objects:
        by_key.setdefault(origin_key(o.xy, o.heading_deg), []).append(o.id)
    key_of = {o.id: origin_key(o.xy, o.heading_deg) for o in objects}
    return tuple(_dc.replace(r, ids=tuple(sorted(by_key[key_of[r.ids[0]]]))) for r in found)


def mark(airport, objects: _t.Sequence[_t.Any], cache, law: Law) -> list[_t.Any]:
    """``objects`` with every walled plate's origin set stamped (module
    docstring): ``walled_plate`` set; out of the MSL guard (27u replaces
    2026-10-20s's guard for this class), the deck verdict and the
    below-grade / basin readings."""
    plates = recognise(airport, objects, cache, law)
    if not plates:
        return list(objects)
    of = {i: p for p in plates for i in p.ids}
    out = []
    for o in objects:
        p = of.get(o.id)
        out.append(o if p is None else _dc.replace(
            o, walled_plate=p, origin_built=False, deck_kind="", deck_evidence=(),
            deck_plate=None, below_grade=None, below_grade_comps=(), witnesses=(),
            buried=()))
    return out


def plates_of(objects: _t.Sequence[_t.Any]) -> tuple[WalledPlate, ...]:
    """The distinct records ``mark`` stamped on ``objects``."""
    seen: dict[tuple, WalledPlate] = {}
    for o in objects:
        p = getattr(o, "walled_plate", None)
        if p is not None:
            seen.setdefault(p.ids, p)
    return tuple(seen.values())


#: :func:`body_plan`'s memo: ``(id(partition), ids) -> (partition, plan)``
_BODY_PLAN: dict[tuple, tuple] = {}


def body_plan(airport) -> _t.Any:
    """NO ROAD UNDER A RUNWAY-END BODY (#2054 round 2, spec R3): the plan
    of every walled plate's static solid — every part of every member of
    its origin set (``Airport.walled_plates`` ids, the load partition's
    member rings), embankment slopes and all, in frame xy; ``None`` when
    there is none.  The walled plate's ``footprint`` is its plate alone
    (MEASURED KCRW ``dsf:obj3228``: 9,040 m² of a 13,802 m² plan), so a
    road under the slopes was capped at the plate.  Derived once per
    partition (memoised); no ``WalledPlate`` field."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    plates = tuple(getattr(airport, "walled_plates", ()) or ())
    part = getattr(airport, "partition", None)
    frame = getattr(airport, "frame", None)
    if not plates or part is None or frame is None:
        return None
    ids = frozenset(i for p in plates for i in p.ids)
    key = (id(part), ids)
    hit = _BODY_PLAN.get(key)
    if hit is not None and hit[0] is part:
        return hit[1]
    to_xy = frame.entry()
    polys = []
    for u in part.units:
        for m in u.members:
            if m.id not in ids:
                continue
            for p in m.parts:
                for rg in getattr(p, "rings", None) or ():
                    if len(rg) < 3:
                        continue
                    g = Polygon([to_xy(lon, lat) for lat, lon in rg])
                    g = g if g.is_valid else g.buffer(0.0)
                    if not g.is_empty:
                        polys.append(g)
    plan = unary_union(polys) if polys else None
    plan = None if plan is None or plan.is_empty else plan
    if len(_BODY_PLAN) >= 4:
        _BODY_PLAN.clear()
    _BODY_PLAN[key] = (part, plan)
    return plan


def log_line(icao: str, plates: _t.Sequence[WalledPlate]) -> str:
    """The build log's one line."""
    if not plates:
        return f"[walled-plate] {icao}: none recognised"
    return (f"[walled-plate] {icao}: {len(plates)} recognised (RULINGS 2026-10-27t/u): "
            + "; ".join(f"{p.end_name or p.runway} inner {p.inner_s:.1f} m, plate y "
                        f"{p.plate_y:+.2f}, wall {p.height_m:.1f} m, step {p.step_m:.1f} m, "
                        f"{len(p.ids)} row(s)" for p in plates))


#: the sidecar ``terrace_joints`` flag the census reads (``check_grade.
#: _terrace_joint_strip_exempt``): the joint is a walled plate's step
JOINT_KEY = "walled_plate"

#: how far outside a plate's footprint a joint point still stands AT it (m):
#: the safety area's end vertices lie on the inner edge
_JOINT_REACH_M = 3.0


def declare_joints(rows: list, plates: _t.Sequence[WalledPlate], to_xy,
                   paths: _t.Collection[str] = ()) -> list:
    """Owner RULINGS 2026-10-27t (#1201): THE WALL AT A WALLED PLATE IS
    LAWFUL.  Every sidecar terrace-joint record (``points`` in lat/lon) is
    flagged :data:`JOINT_KEY` when it is the plate's — its points stand, half
    or more, at a plate's footprint (the step from the safety area's end to
    the foot, under the plate), or it is a declared wall of a plate's own
    object (``shapes`` naming ``<resource>#comp``, ``paths`` the plates'
    resources: KSEA 16C's wing wall meets its plate at the safety area's
    edge) — and 2026-08-01's runway-strip wall ban does not read it.
    ``to_xy(lon, lat)`` is the airport frame."""
    if not plates or not rows:
        return rows
    own = tuple(f"{p}#" for p in paths)
    from shapely.geometry import Point, Polygon
    from shapely.prepared import prep
    near = [prep(Polygon(p.footprint).buffer(_JOINT_REACH_M)) for p in plates]
    for r in rows:
        pts = r.get("points") or []
        if len(pts) < 2:
            continue
        if own and any(str(sh).startswith(own) for sh in (r.get("shapes") or ())):
            r[JOINT_KEY] = True
            continue
        at = sum(1 for la, lo in pts if any(n.contains(Point(*to_xy(lo, la))) for n in near))
        if 2 * at >= len(pts):
            r[JOINT_KEY] = True
    return rows
