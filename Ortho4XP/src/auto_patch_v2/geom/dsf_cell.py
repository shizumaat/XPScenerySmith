"""THE TILE DSF'S VERTEX CELL at a thin wall of terrain: the one number of the
wall-cut law (#2356; spec ``wall-cut-20261201.md`` section 3)."""
from __future__ import annotations

import math

__all__ = ["cell_diagonal_m"]

#: the pool level ``O4_DSF_Wall_Pools`` stores such a wall in
_POOL_LEVEL = 6


def cell_diagonal_m(lat: float) -> float:
    """``s``: the diagonal of a level 6 pool's vertex cell at ``lat``, metres."""
    return 111320.0 / (2 ** _POOL_LEVEL * 65535) * math.hypot(1.0, math.cos(math.radians(lat)))
