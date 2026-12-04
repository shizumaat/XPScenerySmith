"""A PAD SLICE'S RISER, DECLARED (B2; owner RULINGS 2026-12-04f (3)/(4):
"the step is near-vertical, inside the object ... not graded as pavement").

``planar/underside_slices`` cuts a pad at its group's flat underside levels
and stands a one-cell strip (``<slice>#strip``, ``grid`` 0.5 m) between two
slices: the object's own riser.  Its two sides stand closer than the
census's pair horizon, so the census would read the riser as a pavement
step.  One ``terrace_joints`` record (``kind`` ``wall_terrace``, shape
``underside_riser:<ref>``) per run of a slice piece's rim on its pad's
strips -- every pair across the strip touches it -- declared at the step
the solve put across it (each run vertex against every strip vertex across
it within one and a half lattice cells, ``[emit.identity]
min_distinct_spacing_m``), never more than the largest authored step
between two levels of that pad (``model.slice_levels``): the census
forgives the object's riser and prices any excess, as it does a wall's
(``publication.wall_terrace_joints``).  Nothing here names a pack, an object or an airport.
"""
from __future__ import annotations

import math
import typing as _t

from ..law import Law
from ..model.planar import STRIP_SUFFIX, PlanarMap

__all__ = ["slice_riser_joints"]

#: the patch writes elevations to the centimetre (``publication._EMIT_Z_ROUND_M``)
_ROUND_M = 0.01


def _families(planar: PlanarMap) -> dict[str, str]:
    """``slice or sliced pad ref -> its pad key`` (the slices' ``block``)."""
    from ..model.slice_levels import UNDERSIDE_KIND, levels_of
    lands = planar.registries.landings
    out: dict[str, str] = {}
    for ref in levels_of(planar):
        rec = lands.get(ref) or {}
        out[ref] = str(rec["block"]) if rec.get("kind") == UNDERSIDE_KIND else ref
    return out


def slice_riser_joints(planar: PlanarMap, law: Law,
                       z: "_t.Sequence[float] | None") -> list[dict[str, _t.Any]]:
    """The declared risers of every sliced pad (module doc)."""
    from ..model.slice_levels import levels_of
    from .upper_pad_publication import _ring_runs, _to_ll
    lv = levels_of(planar)
    if not lv or z is None:
        return []
    fam = _families(planar)
    top: dict[str, float] = {}
    for key in set(fam.values()):
        ys = [lv[r] for r, k in fam.items() if k == key]
        top[key] = max(ys) - min(ys)
    reach = 1.5 * float(law.tables.emit.identity.min_distinct_spacing_m)
    strips = {r + STRIP_SUFFIX: fam[r] for r in fam if fam[r] != r}
    strip_v: dict[str, set[int]] = {}
    for f in planar.faces.values():
        key = strips.get(str(f.ref))
        if key is not None:
            vs = strip_v.setdefault(key, set())
            for cyc in (f.ring, *f.holes):
                vs.update(planar.ring_vertices(cyc))
    if not strip_v:
        return []
    to_ll = _to_ll(planar)
    out: list[dict[str, _t.Any]] = []
    for fid in sorted(planar.faces):
        f = planar.faces[fid]
        key = fam.get(str(f.ref))
        across = strip_v.get(key or "")
        if not across:
            continue
        own = {v for cyc in (f.ring, *f.holes) for v in planar.ring_vertices(cyc)}
        far = across - own
        for run in _ring_runs(planar, f, lambda v, a=across: v in a):
            h = min(top[key], max(_step(planar, z, v, far, reach) for v in run))
            pts = [list(to_ll(*planar.vertices[v].xy)) for v in run]
            if len(pts) == 1:
                pts = pts * 2
            out.append({"points": pts, "step_m": round(h + _ROUND_M, 4),
                        "declared_step_m": round(h + _ROUND_M, 4), "faced": False,
                        "kind": "wall_terrace", "faces": [],
                        "shapes": [f"underside_riser:{f.ref}"], "gap": False, "roles": [],
                        "pairs": len(run),
                        "length_m": round(sum(math.dist(planar.vertices[a].xy,
                                                        planar.vertices[b].xy)
                                              for a, b in zip(run, run[1:], strict=False)), 2),
                        "height_m": round(h, 3), "lots": 0})
    return out


def _step(planar: PlanarMap, z: _t.Sequence[float], v: int, far: set[int],
          reach: float) -> float:
    """The largest ``|dz|`` from ``v`` to a strip vertex off its own face
    within ``reach``."""
    vx, vy = planar.vertices[v].xy
    return max((abs(float(z[v]) - float(z[w])) for w in far
                if math.hypot(planar.vertices[w].xy[0] - vx,
                              planar.vertices[w].xy[1] - vy) <= reach), default=0.0)
