"""#2324 EACH HELIPAD IS ONE PLANE, TILTING AT MOST 1.5 % (owner
2026-11-29T15:50Z: "a row of helipads, each graded flat ... descending gently
down the hill"; RULINGS 2026-11-29c, 22:23Z: "Allow helipads to tilt up to
1.5%").

``airport/load`` mints every apt.dat row-102 helipad as a pad pavement
(``model/helipad``); ``classify/sources`` cuts it at its own boundary, so
it is its own face.  Here each pad's vertices lie on ONE plane — one plane
PER PAD, never one for all (unlike §42 (1b)'s hard plane): every vertex on
the plane through three basis vertices of the pad (``platform.coplanar_rows``,
no internal step or crease), and the basis triangle's gradient within
``rulesets.common.helipad_max_tilt`` in any direction (``taxi.plane_rows``,
the isotropic cone).  A row of pads on a slope steps with the ground, each
pad tilting with it up to the cap, the apron between them graded by its
ordinary rows (2 %, ``constraints/helipad_apron``).  Level and tilt are the
solve's; no DEM datum is minted here.  Both rows are HARD (``[design]
hard_rulings``, head :data:`RULING`).

A vertex the pad shares with the RUNWAY or TAXI family is left out of the
plane (as ``constraints/door_pad`` does): those are fixed first, and their
edge is not on the pad's plane to the millimetre — the weld is carried by
the ordinary no-step rows across that edge.
"""
from __future__ import annotations

from ..geom.exact import dist
from ..law import Law
from ..model.airport import Airport
from ..model.constraints import Diff, Row, Source
from ..model.helipad import helipad_ref, is_helipad_ref
from ..model.planar import PlanarMap
from .platform import _basis, coplanar_rows
from .taxi import plane_rows

__all__ = ["helipad_level", "GEN", "RULING"]

GEN = "helipad_level"
#: the row head (``[design] hard_rulings``)
RULING = "rulesets.common.helipad_max_tilt pad plane"

STATS: dict[str, dict] = {}


def _helipad_groups(planar: PlanarMap, law: Law) -> dict[str, tuple[int, ...]]:
    """Every pad's vertex group, the runway/taxi-shared vertices left out."""
    p = law.tables.precedence
    king = set(p.runway_family.members) | set(p.taxi_family.members)
    pads: dict[str, set[int]] = {}
    king_v: set[int] = set()
    for f in planar.faces.values():
        vs = set(planar.ring_vertices(f.ring))
        for h in f.holes:
            vs.update(planar.ring_vertices(h))
        if is_helipad_ref(getattr(f, "ref", None)):
            pads.setdefault(helipad_ref(f.ref), set()).update(vs)
        elif f.role in king:
            king_v.update(vs)
    return {ref: tuple(sorted(vs - king_v)) for ref, vs in sorted(pads.items())}


def pad_plane_rows(xy, group: tuple[int, ...], tilt: float, src: Source) -> list[Row]:
    """ONE pad: every vertex on the basis plane, the plane within ``tilt``.
    A pad whose every vertex is the runway's or the taxi family's (an empty
    group) states no row: those surfaces carry it (#2352)."""
    if not group:
        return []
    basis = _basis(xy, list(group)) if len(group) >= 3 else None
    if basis is None:                       # collinear: a chord at the cap
        a = group[0]
        return [Diff(a, b, tilt, d, src) for b in group[1:]
                if (d := dist(xy[a], xy[b])) > 0.0]
    return [*(coplanar_rows(xy, group, src, basis) or ()),
            *plane_rows(basis, xy, tilt, src)]


def helipad_level(planar: PlanarMap, law: Law, airport: Airport) -> list[Row]:
    """ONE tilt-capped plane per helipad pad (module docstring)."""
    groups = _helipad_groups(planar, law)
    STATS[GEN] = {"pads": len(groups),
                  "vertices": sum(len(g) for g in groups.values())}
    tilt = float(law.tables.common.helipad_max_tilt)
    xy = {v: planar.vertices[v].xy for g in groups.values() for v in g}
    rows: list[Row] = []
    for ref, g in groups.items():
        src = Source(GEN, RULING + " (RULINGS 2026-11-29c, #2324)",
                     (ref, f"vertices:{len(g)}"))
        rows.extend(pad_plane_rows(xy, g, tilt, src))
    return rows
