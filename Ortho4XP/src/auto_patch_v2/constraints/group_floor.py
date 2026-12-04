"""THE AIRSIDE FLOOR OF A GROUP'S SHARES, read between the stages (spec
``one-seat-b1b-20261204`` R4; owner RULINGS 2026-10-22q, 2026-10-23b,
2026-12-04a (4); the object stage's ``airport/airside_group_seat.
airside_zeros`` reading, on stage 1's solved levels).

A SHARE is a group's parts in one pack unit (one authored frame).  Its
witnesses are the ground-contact feet of its WALLED parts
(``planar/low_level.walled_feet``) standing on, or within
:data:`airside_group_seat.TOUCH_M` of, rolled-on airside pavement -- only
those within :data:`airside_group_seat.STAND_M` of an aircraft stand or a
jetway where the airport has any (23b).  Each says where the group's zero
must be for that foot to stand on the airside (``airside z - y``, z read on
stage 1's levels at the probe that found the pavement); the share's floor is
``geom.foot_planes.floor_plane`` of them, with at least
:data:`geom.foot_planes.PLANE_MIN_FEET` witnesses.  The share with the most
witnesses seats the group (:func:`group_floors`)."""
from __future__ import annotations

import typing as _t

import numpy as np

__all__ = ["ShareFloor", "share_floors", "group_floors"]


class ShareFloor(_t.NamedTuple):
    """One share's airside floor: its group, unit index, zero, witnesses
    and their frame xy (where the share meets the apron)."""

    gid: int
    unit: int
    z0: float
    feet: int
    xy: tuple[tuple[float, float], ...] = ()


def _stands(airport: _t.Any, to_xy: _t.Callable) -> "np.ndarray | None":
    from ..airport.airside_group_seat import stands_in
    pack = getattr(airport, "pack", None)
    got = stands_in(str(getattr(pack, "apt_dat_path", "") or ""),
                    str(getattr(airport, "icao", "") or ""))
    return np.asarray([to_xy(lo, la) for la, lo in got], float).reshape(-1, 2) if got else None


def _near(xy: np.ndarray, stands: "np.ndarray | None") -> np.ndarray:
    """Per foot: within ``STAND_M`` of a stand (all ``True`` without stands)."""
    import shapely
    from shapely.strtree import STRtree

    from ..airport.airside_group_seat import STAND_M
    if stands is None:
        return np.ones(len(xy), bool)
    out = np.zeros(len(xy), bool)
    hit = STRtree(shapely.points(stands)).query(shapely.points(xy), predicate="dwithin",
                                               distance=STAND_M)
    out[hit[0]] = True
    return out


def share_floors(airport: _t.Any, law: _t.Any, groups: _t.Mapping[int, int],
                 surf: _t.Any) -> list[ShareFloor]:
    """Every share's airside floor (module doc).  ``groups``: part id ->
    group id; ``surf``: ``group_seat._Surface`` (its ``air`` mask,
    ``touching`` and ``airside_z``)."""
    from ..airport.airside_group_seat import storey_m
    from ..geom.foot_planes import PLANE_MIN_FEET, floor_plane
    from ..planar.low_level import walled_feet
    part = getattr(airport, "partition", None)
    if part is None or not groups:
        return []
    to_xy = airport.frame.entry()
    shares: dict[tuple[int, int], list] = {}
    for ui, u in enumerate(part.units):
        for m in u.members:
            for p in m.parts:
                g = groups.get(int(p.pid))
                if g is not None:
                    shares.setdefault((g, ui), []).append((p, None))
    stands = _stands(airport, to_xy)
    storey = storey_m(law)
    out: list[ShareFloor] = []
    for (g, ui), parts in sorted(shares.items()):
        xy, ys = walled_feet(parts, law, to_xy)
        if len(ys) < PLANE_MIN_FEET:
            continue
        X = np.asarray(xy, float).reshape(-1, 2)
        Y = np.asarray(ys, float)
        hit, px, py = surf.touching(X[:, 0], X[:, 1], surf.air)
        at = np.nonzero(hit & _near(X, stands))[0]
        if len(at) < PLANE_MIN_FEET:
            continue
        got = [(z - float(Y[i]), i) for i in at
               if (z := surf.airside_z(px[i], py[i])) is not None]
        if len(got) < PLANE_MIN_FEET:
            continue
        z0 = floor_plane([z for z, _i in got], storey)
        if z0 is not None:
            out.append(ShareFloor(int(g), int(ui), float(z0), len(got),
                                  tuple((float(X[i, 0]), float(X[i, 1])) for _z, i in got)))
    return out


def group_floors(floors: _t.Iterable[ShareFloor]) -> dict[int, ShareFloor]:
    """``gid -> the share with the most witnesses`` (12-04a (4): the
    largest airside contact seats the group)."""
    out: dict[int, ShareFloor] = {}
    for f in floors:
        if f.gid not in out or (f.feet, -f.unit) > (out[f.gid].feet, -out[f.gid].unit):
            out[f.gid] = f
    return out
