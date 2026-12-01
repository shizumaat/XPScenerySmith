"""THE PAVEMENT MEETS A DECK OVER WATER FLUSH (#2156, #2363; owner
2026-12-01T17:06Z: the ground at the deck's ends "staying flat and welding to
the ends").

Every airside vertex standing on a landfall of a deck over water
(``PlanarMap.water_decks``, ``airport/water_deck``) is held at the plate's
own top there: the plate's seat is MSL and stated before the solve, so its
edge is an anchor as a CIFP threshold is -- published with the pack decks'
end lines (``PlanarMap.deck_anchors``, ``DeckAnchor.absolute``), which gives
it the one channel of them all: the pins (``deck_anchor.deck_anchor_pins``),
the chord's knots, the crown's stand-down and the ``deck_end_flush`` census.
"""
from __future__ import annotations

import typing as _t

import numpy as np

from ..geom import exact
from ..law import Law
from ..law.tables import rolled_on_roles
from ..model.planar import PlanarMap
from ..model.structures import DeckAnchor
from .geometry import project_to_chain

__all__ = ["anchors"]

#: a vertex stands on the landfall within this (m): the arrangement's grid
_ON_LINE_M = 0.6
_RUNWAY = ("runway", "runway_crossing")


def _top(fall, xy) -> float:
    """The plate's top on ``fall`` nearest ``xy``."""
    pts = [p[:2] for p in fall.line]
    run = [0.0]
    for a, b in zip(pts, pts[1:], strict=False):
        run.append(run[-1] + exact.hypot(b[0] - a[0], b[1] - a[1]))
    return float(np.interp(project_to_chain(xy, pts)[3], run, [p[2] for p in fall.line]))


def _runway_of(pm: PlanarMap, v: int) -> str:
    return next((str(pm.faces[f].ref) for f in pm.vertices[v].incident_faces
                 if pm.faces[f].role in _RUNWAY), "")


def anchors(pm: PlanarMap, law: Law, ridge: _t.Mapping[str, _t.Iterable[int]]
            ) -> tuple[DeckAnchor, ...]:
    """One :class:`DeckAnchor` per landfall and per family on it (module
    doc): the runway's stations (``ridge``: runway id -> its ridge's
    vertices, the pinned one the ridge's own) and the others'."""
    decks = getattr(pm, "water_decks", ()) or ()
    if not decks:
        return ()
    air = rolled_on_roles(law) | set(_RUNWAY)
    out: list[DeckAnchor] = []
    for d in decks:
        for k, fall in enumerate(d.landfalls):
            pts = [p[:2] for p in fall.line]
            x0, x1 = min(p[0] for p in pts) - 1.0, max(p[0] for p in pts) + 1.0
            y0, y1 = min(p[1] for p in pts) - 1.0, max(p[1] for p in pts) + 1.0
            got: dict[str, list[int]] = {}
            for v, vx in pm.vertices.items():
                x, y = vx.xy
                if not (x0 <= x <= x1 and y0 <= y <= y1) or not any(
                        pm.faces[f].role in air for f in vx.incident_faces if f in pm.faces):
                    continue
                if project_to_chain((x, y), pts)[0] <= _ON_LINE_M:
                    got.setdefault(_runway_of(pm, v), []).append(v)
            for ref, vs in sorted(got.items()):
                vs = sorted(vs)
                tops = tuple(round(_top(fall, pm.vertices[v].xy), 3) for v in vs)
                own = set(ridge.get(ref, ()))
                i = next((j for j, v in enumerate(vs) if v in own), 0)
                out.append(DeckAnchor(
                    d.object_id, f"W{k}" + (f"/{ref}" if ref else ""), vs[i], tuple(vs),
                    tops[i], tops[i], round(tops[i] - tops[0], 6),
                    "runway" if ref else "taxi", ref, tops[i], cut="none",
                    note="a deck over water: its plate's own level (#2156)",
                    line=tuple(pts), absolute=True, station_tops=tops))
    return tuple(out)
