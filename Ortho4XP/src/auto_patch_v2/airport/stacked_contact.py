"""STACKED CONTACT JOINS A GROUP (owner 2026-12-03T05:37Z on #2377: "a roof
that sits on top of a building must be in the same group as its walls ...
any piece whose footprint stands on another piece's top (stacked contact)
joins that piece's group, no matter which view produced it").

The footprint view (``footprint_view``, RULINGS 2026-12-02a) reads a
FREE LINE -- a fence, a hedge, a closed wall ring (12-02a (3)) -- as no
node and no link.  PHLI's building was authored as walls, roof, doors and
glass on one DSF point; its walls read as a closed wall ring, so the roof
standing on them stayed in a group of its own.  A free part that another
piece STANDS ON (its base within the touch gap of the free part's top,
their outlines meeting in plan) or that STANDS ON another piece's top --
a top above the frame's ground -- is no free line: it is part of what it carries or rests on.

Heights are compared only between parts of one authored frame (one plan
unit: one DSF point, one lift), where their authored ``y`` are one
datum.  Nothing here names an airport, a pack or a resource.
"""
from __future__ import annotations

import typing as _t

import numpy as np

__all__ = ["stacked"]


def stacked(parts: _t.Sequence[_t.Any], frames: _t.Sequence[str],
            polys: np.ndarray, free: np.ndarray, other: np.ndarray,
            gap_m: float) -> np.ndarray:
    """Per part, the index of the ``other`` part of the same frame a
    ``free`` part is in STACKED CONTACT with (module doc: one's base within
    ``gap_m`` of the other's top, their outlines (``polys``, one metre
    frame) meeting within ``gap_m``) -- the largest in plan where several
    are -- else -1.  ``height_m`` is a part's solid height (its top is
    ``base_y + height_m``).  The free part JOINS that part's group and
    links nothing else (it is no bridge between two groups)."""
    import shapely
    out = np.full(len(parts), -1, dtype=np.int64)
    fi = np.nonzero(free)[0]
    oi = np.nonzero(other & ~free)[0]
    if not len(fi) or not len(oi) or gap_m <= 0.0:
        return out
    tree = shapely.STRtree(polys[oi])
    a, b = tree.query(polys[fi], predicate="dwithin", distance=gap_m)

    def span(i: int) -> tuple[float, float]:
        lo = float(parts[i].base_y)
        return lo, lo + float(getattr(parts[i], "height_m", 0.0) or 0.0)
    area = shapely.area(polys)
    for x, y in zip(a.tolist(), b.tolist(), strict=True):
        i, j = int(fi[x]), int(oi[y])
        if frames[i] != frames[j] or (out[i] >= 0 and area[out[i]] >= area[j]):
            continue
        (bi, ti), (bj, tj) = span(i), span(j)
        # a TOP is a top only above the frame's ground: two pieces side by
        # side on the ground (a fence beside a kerb) never stack
        if (ti > gap_m and abs(bj - ti) <= gap_m) or (tj > gap_m and abs(bi - tj) <= gap_m):
            out[i] = j
    return out
