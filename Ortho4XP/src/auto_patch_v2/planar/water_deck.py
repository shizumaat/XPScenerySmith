"""THE GROUND UNDER A DECK OVER WATER IS NOT BUILT (#2156, #2363; owner
2026-11-18T03:30Z: "we would need to have no terrain there, only water under
those bridges").

Every cell of the classification -- the runway's, the taxiways', the roads',
the pads' -- is cut at the plate's plan (``planar/cell_knife``), the taxi
centrelines end on its edge, and the zones keep off it
(``Classification.keepouts``): no face, no row and no ground vertex stands
under the deck.  The runway's ridge ends where the runway leaves the deck
(``overlay._ridges_off_cuts`` reads the same mark, :data:`MARK`), so its
profile starts there.  Nothing here names an airport; build-time impact: one
knife where a deck over water was read, none elsewhere.
"""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

from ..airport.water_deck import MIN_WATER_SHARE, land_reader, water_share
from ..geom.parts import line_parts
from .cell_knife import knife_cells

__all__ = ["MARK", "cut_water_decks", "keep_off"]

#: the evidence mark of a cut cell (``overlay._ridges_off_cuts``: the runway
#: ridge is trimmed there)
MARK = "structure_cut"
#: the runway family (a planar module may not reach the constraints)
_RUNWAY = ("runway", "runway_crossing")
#: a centreline piece shorter than this is no centreline (m)
_MIN_LINE_M = 2.0


def keep_off(classification, decks: _t.Sequence):
    """``classification`` with every deck's plan a keep-out (the zones stop
    at it); asked again after the structures, whose keep-outs replace the
    standing ones."""
    if not decks or classification is None:
        return classification
    have = set(classification.keepouts)
    new = [r for r in (tuple(tuple(p) for p in d.ring) for d in decks) if r not in have]
    return _dc.replace(classification, keepouts=(*classification.keepouts, *new))


def cut_water_decks(classification, airport, law) -> tuple[_t.Any, list[str]]:
    """``(classification cut at the plan of every deck of ``airport``, its
    notes)`` (module doc); unchanged with no deck.  What the knife leaves of
    a cell on the water's side of the plate -- the pavement page drawn past
    its edge -- is no ground either."""
    decks = getattr(airport, "water_decks", ()) or ()
    if not decks or classification is None:
        return classification, []
    plans = [Polygon(d.ring, d.holes).buffer(0.0) for d in decks]
    knife = unary_union(plans)
    polys = []
    for c in classification.cells:
        p = Polygon(c.ring, c.holes) if len(c.ring) >= 3 else Polygon()
        polys.append(p if p.is_valid else p.buffer(0.0))
    cells, n = knife_cells(classification.cells, polys, knife, law, (), cut_pads=True, mark=MARK)
    n_wet, land = len(cells), land_reader(airport)
    cells = [c for c in cells if not c.evidence.get(MARK)
             or water_share(Polygon(c.ring, c.holes).buffer(0.0), land) < MIN_WATER_SHARE]
    cells = [_dc.replace(c, id=i) for i, c in enumerate(cells)]
    n_wet -= len(cells)
    lines = []
    for c in classification.cut_lines:
        ln = LineString(c.points) if len(c.points) >= 2 else None
        if ln is None or not ln.intersects(knife):
            lines.append(c)
            continue
        lines += [_dc.replace(c, points=tuple(q.coords))
                  for q in line_parts(ln.difference(knife)) if q.length >= _MIN_LINE_M]
    # a runway in two pieces is one runway: each keeps its id
    cells = [_dc.replace(c, ref=c.ref.split("#")[0]) if c.role in _RUNWAY and c.evidence.get(MARK)
             else c for c in cells]
    out = keep_off(_dc.replace(classification, cells=tuple(cells), cut_lines=tuple(lines)), decks)
    return out, [f"{d.object_id} ({d.resource}): a deck over water, no ground under its "
                 f"{p.area:,.0f} m2 plan" for d, p in zip(decks, plans, strict=True)] + [
        f"{n} cell(s) cut under {len(decks)} deck(s) over water, {n_wet} piece(s) left over "
        f"the water dropped (#2156)"]
