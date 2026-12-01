"""WHERE X-PLANE DRAWS AN OBJECT'S METRES (#2356; owner RULINGS 2026-12-01b).

X-Plane lays an OBJ's metres on its own sphere (:data:`XPLANE_EARTH_R`); the
airport frame is WGS84.  A point ``d`` metres from its anchor is drawn up to
0.3 % of ``d`` away from where WGS84 metres put it (measured LGAV #1883 r3;
KMSO #2356: 0.18 m at 122 m).  This leaf is the ONE placement law, in the
two spellings the engine holds a placement in:

* FRAME metres: :func:`place` / :func:`unplace` / :func:`placement_matrix`
  about a :class:`PlacedXY` -- an anchor that carries its frame's metres per
  object metre and its own north, so every reader is scaled and turned once
  and none can do it again;
* DEGREES: :func:`authored_ll` / :func:`ll_authored`, or an offset's metres
  over :func:`xplane_m_per_deg`.

An anchor that is a bare tuple places unscaled (a synthetic frame in a twin;
a local frame already in object metres says so with :data:`OBJECT_METRES`).
:data:`_STRICT` makes a bare tuple an error: the proof of a replay under it that
no reader drops the scale.  Pure arithmetic; nothing here names an airport.
"""
from __future__ import annotations

import math
import typing as _t

from .deg_metres import m_per_deg_exact

__all__ = ["XPLANE_EARTH_R", "xplane_m_per_deg", "xplane_metre_scale", "PlacedXY",
           "OBJECT_METRES", "as_placed", "scale_of", "turn_of", "anchor_at", "place", "unplace",
           "placement_matrix", "authored_ll", "ll_authored", "place_matrix"]

#: X-Plane's earth radius, metres: the sphere an OBJ's metres are laid out on
XPLANE_EARTH_R = 6378145.0
_DEG = XPLANE_EARTH_R * math.pi / 180.0


def xplane_m_per_deg(lat: float) -> tuple[float, float]:
    """``(latitude, longitude)`` object metres per degree at ``lat``."""
    return _DEG, _DEG * math.cos(math.radians(lat))


def xplane_metre_scale(lat: float) -> tuple[float, float]:
    """``(east, north)``: the frame's metres per metre of an OBJ placed at
    ``lat``.  MEASURED LGAV (37.93 N, #1883 r3): 1.0012 east, 0.9971 north,
    so a pack shell's face 1 km north of its anchor read 2.9 m off where
    X-Plane draws it."""
    m_lat, m_lon = m_per_deg_exact(lat)
    x_lat, x_lon = xplane_m_per_deg(lat)
    return m_lon / x_lon, m_lat / x_lat


class PlacedXY(tuple):
    """A placement's anchor ``(east, north)`` carrying ``scale``, its frame's
    metres per object metre ``(east, north)``, and ``turn``, radians the
    frame's north stands clockwise of the anchor's own (the meridians
    converge: 0.5 m at 1 km from an anchor 3 km off the frame's origin at
    45 N).  Equal to, and hashed as, the plain pair."""

    scale: tuple[float, float]
    turn: float

    def __new__(cls, xy: _t.Iterable[float], scale: tuple[float, float] = (1.0, 1.0),
                turn: float = 0.0) -> "PlacedXY":
        self = super().__new__(cls, xy)
        self.scale, self.turn = scale, turn
        return self


#: the anchor of a local frame already in OBJECT metres (``pack_trees``)
OBJECT_METRES = PlacedXY((0.0, 0.0))

#: ``True`` refuses (``TypeError``) a bare tuple as an anchor
_STRICT = False


def scale_of(xy: _t.Any) -> tuple[float, float]:
    """The metres per object metre anchor ``xy`` carries."""
    s = getattr(xy, "scale", None)
    if s is None:
        if _STRICT:
            raise TypeError("a placement anchor without its metre scale")
        return (1.0, 1.0)
    return s


def as_placed(xy: _t.Any) -> PlacedXY:
    """``xy`` as two floats, its scale and north kept."""
    return PlacedXY((float(xy[0]), float(xy[1])), scale_of(xy), turn_of(xy))


def turn_of(xy: _t.Any) -> float:
    """The frame's north clockwise of anchor ``xy``'s own, radians."""
    return getattr(xy, "turn", 0.0)


def anchor_at(to_xy: _t.Callable, lat: float, lon: float) -> _t.Any:
    """The anchor of the row at ``(lat, lon)`` in the frame ``to_xy`` enters
    (``Frame.entry``: with its scale and its north; a bare function's bare)."""
    return (getattr(to_xy, "placer", None) or to_xy)(lon, lat)


def place(xy: _t.Any, heading_deg: float, x: _t.Any, z: _t.Any) -> tuple:
    """Authored plan ``(x, z)`` (scalars or arrays) -> frame ``(east,
    north)``: OBJ8's x east, z south, turned clockwise by the heading."""
    h = math.radians(heading_deg) - turn_of(xy)
    s, c = math.sin(h), math.cos(h)
    e, n = scale_of(xy)
    if e == 1.0 and n == 1.0:
        return xy[0] + x * c - z * s, xy[1] - (x * s + z * c)
    return xy[0] + (x * c - z * s) * e, xy[1] - (x * s + z * c) * n


def unplace(xy: _t.Any, heading_deg: float, east: _t.Any, north: _t.Any) -> tuple:
    """The inverse of :func:`place`: frame -> authored plan ``(x, z)``."""
    h = math.radians(heading_deg) - turn_of(xy)
    s, c = math.sin(h), math.cos(h)
    e, n = scale_of(xy)
    dx, dy = (east - xy[0]) / e, (north - xy[1]) / n
    return dx * c - dy * s, -dx * s - dy * c


def placement_matrix(xy: _t.Any, heading_deg: float) -> list[float]:
    """:func:`place` as ``shapely.affinity``'s ``[a, b, d, e, xoff, yoff]``."""
    h = math.radians(heading_deg) - turn_of(xy)
    s, c = math.sin(h), math.cos(h)
    e, n = scale_of(xy)
    return [c * e, -s * e, -s * n, -c * n, xy[0], xy[1]]


def authored_ll(lat: float, lon: float, heading_deg: float, x: _t.Any, z: _t.Any
                ) -> tuple:
    """Authored plan ``(x, z)`` of the row at ``(lat, lon)`` -> ``(lat, lon)``."""
    ml, mo = xplane_m_per_deg(lat)
    e, n = place(OBJECT_METRES, heading_deg, x, z)
    return lat + n / ml, lon + e / mo


def ll_authored(lat: float, lon: float, heading_deg: float, at_lat: _t.Any, at_lon: _t.Any
                ) -> tuple:
    """The inverse of :func:`authored_ll`: the authored ``(x, z)`` of the
    point ``(at_lat, at_lon)``."""
    ml, mo = xplane_m_per_deg(lat)
    return unplace(OBJECT_METRES, heading_deg, (at_lon - lon) * mo, (at_lat - lat) * ml)


def place_matrix(dx: float, dz: float, heading_deg: "float | None"
                 ) -> tuple[float, float, float, float, float, float]:
    """The ``[a, b, d, e, xoff, yoff]`` taking one member's AUTHORED
    ``(x, z)`` into the unit frame (object metres) — :func:`placement_matrix`'s for a placed
    member, and a pure TRANSLATION for ``heading_deg`` None (the dry roll-up,
    ``airport/obj8_grade._part_row``).  APPLIED by
    ``airport/frame_entry.enter``, which §51 (2) makes the one site that
    puts a placement affine on a polygon."""
    if heading_deg is None:
        return (1.0, 0.0, 0.0, 1.0, dx, dz)
    return tuple(placement_matrix(PlacedXY((dx, dz)), heading_deg))
