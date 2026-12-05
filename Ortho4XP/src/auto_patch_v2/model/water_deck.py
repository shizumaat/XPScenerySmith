"""THE DECK OVER WATER (#2156, #2363; owner 2026-11-18T03:30Z, 2026-12-01T17:06Z):
the record of a pack's hard plate standing over the water -- a runway pier, a
taxiway bridge between two islands -- that the load stage reads
(``airport/water_deck``) and every later stage takes whole: the planar map
cuts its ground away (``planar/water_deck``), every trend is blind inside it
(``constraints/deck_anchor.deck_holes``) and the pavement meeting it is held
at the plate's top (``constraints/water_deck``).

Data only (no shapely, no numpy -- ``test_model.py``).  Frame metres, MSL.
"""
from __future__ import annotations

import dataclasses as _dc

from .frame import XY

__all__ = ["WaterDeck", "DeckLandfall"]


@_dc.dataclass(frozen=True)
class DeckLandfall:
    """One LANDFALL: a stretch of the plate's edge where the airport's
    pavement runs on from the plate onto land.  ``line`` is the edge there
    as ``(x, y, top)``, ``runway`` the runway running over it (``""``: a
    taxiway or an apron)."""

    line: tuple[tuple[float, float, float], ...]
    runway: str = ""


@_dc.dataclass(frozen=True)
class WaterDeck:
    """One hard plate over the water: its placement, its plan (exterior and
    holes) and its landfalls."""

    object_id: str
    resource: str
    ring: tuple[XY, ...]
    holes: tuple[tuple[XY, ...], ...]
    landfalls: tuple[DeckLandfall, ...]
    #: the share of the plan with no land under it (the report)
    water_share: float = 1.0
