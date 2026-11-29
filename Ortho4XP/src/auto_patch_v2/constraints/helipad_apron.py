"""THE HELICOPTER APRON GRADES AT UP TO 2 % (owner RULINGS 2026-11-29a, #2324:
"Yes, allow 2% on helicopter aprons").

A page a row-102 helipad stands on or fronts is a HELICOPTER APRON
(``classify/open_default.apron_witness``, A1 for every face of it).  Held to
the apron's own tiers (1.5 % hard, 1 % preferred) a pad row on a hill
falling ~1.8 % was cut metres into it; at the helicopter cap the row steps
down with the ground, each pad still ONE flat level (``constraints/helipad``).

The cap rides on the ONE per-face cap record the solve, v2 verify and the
census already read (``PlanarMap.taxi_caps`` -> ``precedence.face_cap`` /
``taxi_cap_for``; sidecar ``taxi_yield_caps``; way tag
``o4_grade_law_cap_taxi_yield``) as a :class:`~.runway_yield.TaxiYield`
whose ``ref`` is the helipad (``model.helipad.is_helipad_ref``) — so no
reader needs an edit to price it, and ``constraints/apron`` reads that ref
to drop the 1 % preference on the face (its preference is its cap: the
ground governs within it).

A face is a helicopter apron when it is an apron face of a page (its ref
up to ``#``) one of whose apron faces shares a ring vertex with a helipad
face — the pad is cut at its own boundary, so a pad on or touching the page
shares its rim — or a pad face itself.  The value is law
(``rulesets.common.helicopter_apron_max_grade``), never above the 29ac
pavement fallback.
"""
from __future__ import annotations

import typing as _t

from ..law import Law
from ..law.tables import pavement_fallback_cap, role_cap
from ..model.helipad import helipad_ref, is_helipad_ref
from ..model.planar import PlanarMap
from .runway_yield import TaxiYield

__all__ = ["helicopter_apron_caps", "is_helicopter_record"]

APRON = "apron"


def is_helicopter_record(rec: _t.Any) -> bool:
    """Is this per-face cap record a helicopter apron's (its ref a pad)?"""
    return is_helipad_ref(getattr(rec, "ref", None))


def _page(ref: str) -> str:
    return str(ref).split("#", 1)[0]


def _rim(pm: PlanarMap, f) -> _t.Iterator[int]:
    for cyc in (f.ring, *f.holes):
        yield from pm.ring_vertices(cyc)


def helicopter_apron_caps(pm: PlanarMap, law: Law) -> dict[int, TaxiYield]:
    """Apron face id -> its helicopter-apron cap record; empty (nothing
    built) where the map carries no helipad face."""
    pads = {fid for fid, f in pm.faces.items() if is_helipad_ref(f.ref)}
    rc = role_cap(law, APRON)
    if not pads or rc is None:
        return {}
    heli = min(float(law.tables.common.helicopter_apron_max_grade),
               pavement_fallback_cap(law))
    if heli <= rc.longitudinal:
        return {}
    pad_at = {v: helipad_ref(pm.faces[fid].ref) for fid in sorted(pads)
              for v in _rim(pm, pm.faces[fid])}
    fronted: dict[str, str] = {}          # page -> the first pad touching it
    for fid, f in pm.faces.items():
        if f.role == APRON and fid not in pads:
            hit = next((pad_at[v] for v in _rim(pm, f) if v in pad_at), None)
            if hit is not None:
                fronted.setdefault(_page(f.ref), hit)
    out: dict[int, TaxiYield] = {}
    for fid, f in pm.faces.items():
        if f.role != APRON:
            continue
        pad = helipad_ref(f.ref) if fid in pads else fronted.get(_page(f.ref))
        if pad is not None:
            out[fid] = TaxiYield(fid, pad, heli, rc.longitudinal, heli)
    return out
