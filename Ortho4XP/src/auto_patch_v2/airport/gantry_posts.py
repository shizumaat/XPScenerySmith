"""THE LIGHTS OF A SEATED GANTRY STAND ON THE TOPS OF ITS POSTS (owner
RULINGS 2026-11-30f, #2243).  A light whose own LEG hangs below its base,
on a row where a POST of the gantry rises from the top beams, has its base
at that post's top; every row riding the gantry takes that ONE lift, so the
author's spacing holds.  Geometry only, never a name: a post is a connected
solid over the top beam plane, slender, starting at the plane; a leg
reaches further under its object's base than the lamp stands over it.
Rows that disagree on the lift: none, reported."""
from __future__ import annotations

import os
import typing as _t

import numpy as np

__all__ = ["post_lift", "reads_leg"]

#: a post is at least this many times as tall as its wider plan side
_SLENDER = 4.0


def reads_leg(pack_root: str, installed_root: str, min_m: float
              ) -> _t.Callable[[str], bool]:
    """``resource -> its static geometry hangs a leg below its base``.  The
    library is that of the install ``installed_root`` stands in (the plan's
    pack: a pack copy has no library of its own)."""
    from . import obj8 as _obj8
    from .buried_sink import _library_index
    from .msl_feet import static_vertices
    from .pack import authored_source
    index = _library_index(installed_root)
    memo: dict[str, bool] = {}

    def read(res: str) -> bool:
        phys = _obj8.resolve_resource(res, pack_root, index)
        path = authored_source(phys, pack_root)[0] if phys else None
        if not path or not os.path.isfile(path):
            return False
        try:
            v = static_vertices(_obj8.parse_obj8(path))
        except (OSError, ValueError):
            return False
        return v is not None and float(-v[:, 1].min()) > max(min_m, float(v[:, 1].max()))

    def has_leg(res: str) -> bool:
        if res not in memo:
            memo[res] = read(res)
        return memo[res]
    return has_leg


def _posts(frame: _t.Any, plane: float, tol_m: float, min_m: float) -> list[tuple]:
    """``(x0, x1, z0, z1, top y)`` of every post over ``plane``."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    t = frame.deck.tris
    y = t[:, :, 1]
    t = t[(y.min(1) >= plane - tol_m) & (y.max(1) > plane + tol_m)]
    if not t.shape[0]:
        return []
    _u, v = np.unique(np.round(t.reshape(-1, 3), 3), axis=0, return_inverse=True)
    v = v.reshape(-1, 3)
    ij = np.concatenate([v[:, [0, 1]], v[:, [1, 2]]])
    n = int(v.max()) + 1
    _n, label = connected_components(
        coo_matrix((np.ones(len(ij)), (ij[:, 0], ij[:, 1])), shape=(n, n)), directed=False)
    part = label[v[:, 0]]
    out = []
    for k in np.unique(part):
        p = t[part == k].reshape(-1, 3)
        lo, hi = p.min(0), p.max(0)
        tall = float(hi[1] - lo[1])
        if (lo[1] <= plane + tol_m and tall > min_m
                and tall >= _SLENDER * float(max(hi[0] - lo[0], hi[2] - lo[2]))
                and np.ptp(p[:, 0]) > 0.0 and np.ptp(p[:, 2]) > 0.0):
            out.append((float(lo[0]), float(hi[0]), float(lo[2]), float(hi[2]), float(hi[1])))
    return out


def post_lift(frames: _t.Sequence[_t.Any], plane: float,
              riders: _t.Sequence[tuple[_t.Any, float]],
              has_leg: _t.Callable[[str], bool], *, contact_m: float,
              fit_m: float) -> float:
    """The one lift of a gantry's ``riders`` -- ``(row, height of its base
    over the gantry's zero)`` -- over its top beam ``plane``; 0 where none
    stands at a post, or they disagree by more than ``fit_m``."""
    from .frame_riders import _local
    posts = [(f, p) for f in frames for p in _posts(f, plane, fit_m, contact_m)]
    lifts = []
    for row, h in riders if posts else ():
        near = []
        for f, (x0, x1, z0, z1, top) in posts:
            x, z = _local(f, float(row.lat), float(row.lon))
            gap = float(np.hypot(max(x0 - x, 0.0, x - x1), max(z0 - z, 0.0, z - z1)))
            if gap <= contact_m and top > h:
                near.append((gap, top))
        if near and has_leg(str(row.def_path)):
            lifts.append(min(near)[1] - h)
    if not lifts:
        return 0.0
    if max(lifts) - min(lifts) > fit_m:
        print(f"  [gantry] {len(lifts)} lights at posts disagree on their lift "
              f"({min(lifts):.2f} to {max(lifts):.2f} m): the lights stay on the beams")
        return 0.0
    return float(np.median(lifts))
