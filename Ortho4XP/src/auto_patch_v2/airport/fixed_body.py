"""THE FIXED-ON-GROUND BUILDINGS OF THE PACK (issue #2274; spec
``.harness/findings/tffj-slope-20261201/SPEC.md`` R1): the walled bodies a
pack-local ``.agp`` row drapes (``OBJ_DRAPED``).

X-Plane stands such a piece rigid on the drawn ground under its own point,
whatever the row's datum: no lift moves it (``agp_pieces.FIXED_ON_GROUND``)
and an ``.agp`` row is never re-seated, so it is in no footprint unit and no
cluster.  Its ground is the only thing that can seat it, and
``geom/pad_base_slope`` reads the plane published here.

THE READ is the underside map's (``geom/underside_map``): the piece's static
solid triangles in its own frame, on half its cell (a station stands
to a quarter metre, so a foot line fits within the rms law), the ground contacts being
what stands within ``[basin] contact_band_m`` of the seat.  A wall has no
plan area, so its edges are sampled onto the grid as foot samples
(:func:`_wall_samples`).  The OUTER stations -- those open to the outside of
the plan, never a court's or a hall's inner edge -- give the seat plane
(``geom/seat_plane``): a wall's foot, or the edge of the paved floor the
building itself carries out to the ground.  Nothing here names an airport; no DEM, no mesh."""
from __future__ import annotations

import dataclasses as _dc
import os
import typing as _t

import numpy as np

from ..geom import underside_map as _um
from ..geom.seat_plane import SeatPlane, seat_plane

__all__ = ["attach_fixed_bodies", "log_line"]


#: an authored-frame plan outline: polygons' outer rings as ``(east, north)``
_Rings = tuple[tuple[tuple[float, float], ...], ...]


@_dc.dataclass(frozen=True)
class _FixedBody:
    """One draped walled body.  ``rings`` its plan outline as ``(lat, lon)``
    rings (empty with no seat plane), ``origin`` ``(lat, lon)`` its point."""

    row: str
    resource: str
    origin: tuple[float, float]
    heading_deg: float
    rings: _Rings
    seat: "SeatPlane | None"
    #: the seat plane's feet as ``(lat, lon, low, high)``
    feet: tuple[tuple[float, float, float, float], ...] = ()
    #: the seat plane as a member's base profile carries its slope
    #: (``(d/dx, d/dz)`` authored, ``geom/pad_base_slope``)
    base_profile: _t.Mapping[str, _t.Any] = _dc.field(default_factory=dict)


@_dc.dataclass(frozen=True)
class _Reading:
    """What one OBJ8 says of itself, kept per file (``file_readings`` kind
    ``fixed_body``)."""

    body: bool
    seat: "SeatPlane | None" = None
    rings: _Rings = ()


def _wall_samples(walls: np.ndarray, step: float) -> np.ndarray:
    """Points along every edge of the triangles ``walls`` at most half a
    cell apart."""
    e = np.concatenate([walls[:, [0, 1]], walls[:, [1, 2]], walls[:, [2, 0]]])
    k = np.maximum(np.ceil(np.hypot(*(e[:, 1, :2] - e[:, 0, :2]).T) / (0.5 * step)), 1
                   ).astype(np.int64)
    i = np.repeat(np.arange(len(e)), k + 1)
    at = np.arange(len(i)) - np.repeat(np.r_[0, np.cumsum(k + 1)[:-1]], k + 1)
    s = (at / k[i])[:, None]
    return e[i, 0] * (1.0 - s) + e[i, 1] * s


def _outer(P: np.ndarray, ii: np.ndarray, jj: np.ndarray) -> np.ndarray:
    """Which cells ``(ii, jj)`` of the plan ``P`` touch its outside."""
    from scipy import ndimage
    lab, _n = ndimage.label(np.pad(~P, 1, constant_values=True))
    out = ndimage.binary_dilation(lab == lab[0, 0])
    return out[ii + 1, jj + 1]


def _triangles(geom) -> "tuple[np.ndarray, np.ndarray] | None":
    """The static solid triangles as ``(east, north, y)`` of the authored
    frame and their unit normals' ``|y|``."""
    v = geom.vertices[geom.solid]
    keep = np.ones(len(v), dtype=bool)
    for flag in ("animated", "under_terrain"):
        a = getattr(geom, flag, None)
        if a is not None and a.shape[0] == len(v):
            keep &= ~a
    v = v[keep]
    if not len(v):
        return None
    nrm = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
    ny = np.abs(nrm[:, 1]) / np.maximum(np.linalg.norm(nrm, axis=1), 1e-12)
    return np.stack([v[:, :, 0], -v[:, :, 2], v[:, :, 1]], axis=2).astype(float), ny


def _outline(g: "_um.Layers") -> _Rings:
    """The plan of ``g``'s covered cells as outer rings."""
    from shapely.geometry import box
    from shapely.ops import unary_union
    boxes = []
    for i, row in enumerate(np.isfinite(g.top)):
        edge = np.flatnonzero(np.diff(np.r_[False, row, False].astype(np.int8)))
        n = g.n0 + i * g.step
        boxes += [box(g.e0 + a * g.step, n, g.e0 + b * g.step, n + g.step)
                  for a, b in zip(edge[::2], edge[1::2], strict=True)]
    u = unary_union(boxes)
    return tuple(tuple((float(x), float(y)) for x, y in p.exterior.coords[:-1])
                 for p in getattr(u, "geoms", (u,)))


def _read_body(geom, law) -> _Reading:
    """Whether one OBJ8 is a building, and its seat plane and outline in
    its authored frame.  No building: its solid plan under ``[building_pad]
    min_area_m2``, or no walls of :data:`underside_map.WALL_M`."""
    st = law.tables.structures
    got = _triangles(geom) if geom is not None and len(geom.solid) else None
    if got is None:
        return _Reading(False)
    tri, ny = got
    if np.prod(np.ptp(tri[:, :, :2].reshape(-1, 2), axis=0)) < st.building_pad.min_area_m2:
        return _Reading(False)
    flat = ny >= float(st.basin.floor_plate_normal_y_min)
    band = float(st.basin.contact_band_m)
    storey = float(st.building_pad.low_level_min_step_m)
    walls = tri[~flat]
    if not len(walls) or np.ptp(walls[:, :, 2]) < _um.WALL_M:
        return _Reading(False)
    pts = _wall_samples(walls, 0.5 * _um.CELL_M)
    g = _um.rasterise_layers(tri, flat, np.full(len(tri), band), step=0.5 * _um.CELL_M,
                             feet=pts[pts[:, 2] <= band])
    if g is None or float(np.isfinite(g.top).sum()) * g.step ** 2 \
            < st.building_pad.min_area_m2:
        return _Reading(False)
    P = _um._contact_plan(g, storey)
    s = _um._stations(g, P, storey)
    out = _outer(P, s["ii"], s["jj"])
    if not out.any():
        return _Reading(True)
    bp = st.base_profile
    plane = seat_plane(
        s["e"][out], s["n"][out], s["lo"][out],
        np.isin(s["kind"][out], (_um.KINDS.index("wall"), _um.KINDS.index("skirt"))),
        cell=g.step, min_run_m=float(bp.sloped_min_extent_m),
        min_grade=float(law.tables.emit.within_shape.pad_slope_max), max_grade=float(bp.sloped_max),
        rms_m=float(bp.sloped_pad_rms_m), float_m=float(bp.sloped_pad_rms_m),
        bury_m=float(law.tables.emit.cockpit.visual_m))
    return _Reading(True, plane, _outline(g) if plane is not None else ())


def _reading(cache, path: str, law) -> _Reading:
    """:func:`_read_body` of the file at ``path``, kept per file across builds."""
    from . import obj8 as _obj8
    got = _obj8.read_ahead(cache, "fixed_body", path)
    if got is None:
        try:
            got = _read_body(_obj8.parse_obj8(path), law)
        except OSError:
            got = _Reading(False)
        _obj8.keep_reading(cache, "fixed_body", path, got)
    return got


def _placed(row: str, p, r: _Reading) -> _FixedBody:
    """The reading ``r`` of one draped piece ``p`` (``agp_pieces``), where
    it stands."""
    from .agp_pieces import _to_ll

    def ll(e: float, n: float) -> tuple[float, float]:
        lon, lat = _to_ll(p.lon, p.lat, p.heading_deg, e, n)
        return lat, lon
    rings = tuple(tuple(ll(e, n) for e, n in ring) for ring in r.rings)
    feet = tuple((*ll(e, n), low, high) for e, n, low, high in (r.seat.feet if r.seat else ()))
    slope = {"slope": (r.seat.gx, -r.seat.gn)} if r.seat else {}
    return _FixedBody(row, os.path.basename(p.obj), (p.lat, p.lon), p.heading_deg,
                     rings, r.seat, feet, slope)


def attach_fixed_bodies(airport, law, cache):
    """``airport`` with ``fixed_bodies``: every draped building its pack's
    ``.agp`` rows place, in row order."""
    from . import agp_pieces as _ap
    from .agp_group import members_of
    out: list[_FixedBody] = []
    read: dict[str, _Reading] = {}
    for m in members_of(airport):
        for p in _ap.draped_pieces(m.agp, m.lon, m.lat, m.heading_deg):
            if p.obj not in read:
                read[p.obj] = (_reading(cache, p.obj, law) if os.path.isfile(p.obj)
                               else _Reading(False))
            r = read[p.obj]
            if r.body:
                out.append(_placed(m.row, p, r))
    return _dc.replace(airport, fixed_bodies=tuple(out))


def log_line(icao: str, bodies: _t.Sequence[_FixedBody]) -> str:
    """The build log's one line on the fixed-on-ground buildings."""
    got = [b for b in bodies if b.seat is not None]
    return (f"[{icao}] fixed-on-ground buildings (#2274): {len(bodies)} draped, "
            f"{len(got)} with a seat plane" + "".join(
                f"; {b.resource} {100 * b.seat.grade:.2f} % over {b.seat.run_m:.1f} m, rms "
                f"{b.seat.rms_m:.3f} m, worst float {b.seat.float_max_m:+.2f} m" for b in got))
