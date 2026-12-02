"""THE FIXED-ON-GROUND BUILDINGS OF THE PACK (issue #2274; spec
``.harness/findings/tffj-slope-20261201/SPEC.md`` R1): the walled bodies a
pack-local ``.agp`` row drapes (``OBJ_DRAPED``).

X-Plane stands such a piece rigid on the drawn ground under its own point,
whatever the row's datum: no lift moves it (``agp_pieces.FIXED_ON_GROUND``)
and an ``.agp`` row is never re-seated, so it is in no footprint unit and no
cluster.  Its ground is the only thing that can seat it, and
``geom/pad_base_slope`` reads the plane published here.

THE READ is the body's own edges (``geom/foot_outline``, RULINGS
2026-12-01h (4)): the outline of its low solid and the lowest mesh edge on
it, exact, with no grid; ``geom/seat_plane`` reads the seat plane off those
pieces: a wall's foot, or the edge of the paved floor the building itself
carries out to the ground.  Nothing here names an airport; no DEM, no mesh."""
from __future__ import annotations

import dataclasses as _dc
import os
import typing as _t

import numpy as np

from ..geom import underside_map as _um
from ..geom.foot_outline import foot_rings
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
    walls = tri[~flat]
    if not len(walls) or np.ptp(walls[:, :, 2]) < _um.WALL_M:
        return _Reading(False)
    bp = st.base_profile
    tol = float(bp.sloped_pad_rms_m)
    rings = foot_rings(tri, flat, storey_m=float(st.building_pad.low_level_min_step_m),
                       min_area_m2=float(st.building_pad.min_area_m2), tol_m=tol,
                       wall_m=_um.WALL_M)
    if not rings:
        return _Reading(False)
    plane = seat_plane(
        [p for _r, p in rings], gap_m=_um.CELL_M, min_run_m=float(bp.sloped_min_extent_m),
        min_grade=float(law.tables.emit.within_shape.pad_slope_max),
        max_grade=float(bp.sloped_max), tol_m=tol, bury_m=float(law.tables.emit.cockpit.visual_m))
    return _Reading(True, plane, tuple(r for r, _p in rings) if plane is not None else ())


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
                f"; {b.resource} {100 * b.seat.grade:.2f} % over {b.seat.run_m:.1f} m, max dev "
                f"{b.seat.dev_m:.3f} m, worst float {b.seat.float_max_m:+.2f} m" for b in got))
