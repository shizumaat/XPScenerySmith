"""#2324 EACH HELIPAD IS ONE LEVEL (owner 2026-11-29T15:50Z: "a row of
helipads, each graded flat ... descending gently down the hill").

``airport/load`` mints every apt.dat row-102 helipad as a pad pavement
(``model/helipad``); ``classify/sources`` cuts it at its own boundary, so
it is its own face.  Here each pad's vertices are ONE ``Flat`` group — one
group PER PAD, never one for all (unlike §42 (1b)'s hard plane): a row of
pads on a slope steps with the ground, each pad at its own level, the
apron between them graded by its ordinary rows.  The level is the solve's
(the apron's datum and trend rows choose it); no DEM datum is minted here.

A vertex the pad shares with the RUNWAY or TAXI family is left out of the
group (as ``constraints/door_pad`` does): those are fixed first, and their
edge is not level to the millimetre — the weld is carried by the ordinary
no-step rows across that edge.
"""
from __future__ import annotations

from ..law import Law
from ..model.airport import Airport
from ..model.constraints import Flat, Row, Source
from ..model.helipad import helipad_ref, is_helipad_ref
from ..model.planar import PlanarMap

__all__ = ["helipad_level", "GEN"]

GEN = "helipad_level"
RULING = "each helipad is ONE level, at its own height (owner 2026-11-29, #2324)"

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


def helipad_level(planar: PlanarMap, law: Law, airport: Airport) -> list[Row]:
    """ONE ``Flat`` per helipad pad (module docstring)."""
    groups = _helipad_groups(planar, law)
    STATS[GEN] = {"pads": len(groups),
                  "vertices": sum(len(g) for g in groups.values())}
    return [Flat(g, Source(GEN, RULING, (ref, f"vertices:{len(g)}")))
            for ref, g in groups.items() if len(g) >= 2]
