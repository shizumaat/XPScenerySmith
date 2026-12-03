"""A HELD SPLIT-LEVEL TERMINAL SEATS AT THE AIRSIDE FLOOR THE PATCH HELD IT AT
(#2385; owner RULINGS 2026-12-01i (3): "the apron grades to the airside
frontage, and then the groundside grades to meet the bottom of the
groundside parts"; 2026-11-25g: a terminal's airside and groundside are
expected at different levels).

The patch reads a terminal-sized unit's two floors ONCE
(``airport/unit_storey.unit_levels``, published as the sidecar's
``terminal_frontages``): its AIRSIDE floor ``air_y`` stands on the held
block's datum ``D`` and its groundside floor on the block's lower level
``D + rise`` (``planar/low_level``, the rise read from ``air_y``).  The
object stage read the same unit's zero a second way -- ``D`` less the
median foot of its WALLS (RULINGS 2026-10-22b) -- and where every walled
foot stands on the LOWER level the two readings part by the storey.
MEASURED LDSP ``unit:5`` on ``building1`` (D 18.67, 43.5366, 16.2990):
the patch held ``air_y`` +3.00, the object stage's walls (the landside
entrance and hall, all on ``building1/p1`` at 12.97) read a base of -0.19,
and the terminal stood at 18.86 -- its airside floors 3.19 m over the pad.

ONE DERIVATION: the patch publishes each held record's ``(block, unit,
air_y)`` on the graded surface's provenance (:data:`KEY`,
``pipeline/emit_stage``); the pad reader carries it on the block's
:class:`anchor_rule.PadRing` (``floors``); ``footprint_unit.
plan_unit_datums`` seats a unit standing on that block, and of that
partition unit, at ``D - air_y`` in place of its walls' base.  Any other
unit, block or verdict reads as before.

Nothing here names an airport, a pack or a resource.
"""
from __future__ import annotations

import typing as _t

__all__ = ["KEY", "floor_base", "floors_by_block", "records"]

#: the graded surface's provenance key: ``[[block ref, unit id, air_y]]``
KEY = "terminal_floors"
#: the ``terminal_frontages`` verdict whose floors the patch held
_HELD = "held"


def records(frontages: _t.Iterable[_t.Mapping[str, _t.Any]]) -> list[list]:
    """``[[block, unit, air_y]]`` of every HELD frontage record standing on
    a block (``pipeline/frontage_publication.terminal_frontage_records``)."""
    out = []
    for r in frontages or ():
        if r.get("verdict") == _HELD and r.get("block") and r.get("air_y") is not None:
            out.append([str(r["block"]), str(r["unit"]), float(r["air_y"])])
    return sorted(out)


def floors_by_block(doc: _t.Mapping[str, _t.Any]) -> dict[str, tuple[tuple[str, float], ...]]:
    """``block ref -> ((unit id, air_y), ...)`` off a parsed graded
    document; empty for a surface graded before :data:`KEY`."""
    out: dict[str, list[tuple[str, float]]] = {}
    for block, unit, air_y in ((doc or {}).get("provenance") or {}).get(KEY) or ():
        out.setdefault(str(block), []).append((str(unit), float(air_y)))
    return {k: tuple(sorted(v)) for k, v in out.items()}


def floor_base(un: _t.Any, plan: _t.Any, pad: _t.Any) -> "float | None":
    """The held airside floor ``air_y`` the plan unit ``un`` stands at on
    ``pad`` -- where the pad carries ONE floor of the partition unit all of
    ``un``'s bodies belong to -- else ``None`` (the walls' base stands)."""
    floors = getattr(pad, "floors", ()) or ()
    if not floors:
        return None
    units = getattr(plan, "units", ())
    mine = {str(units[k[0]].id) for k in getattr(un, "bodies", ()) if 0 <= k[0] < len(units)}
    if len(mine) != 1:
        return None
    ys = {y for u, y in floors if u in mine}
    return ys.pop() if len(ys) == 1 else None
