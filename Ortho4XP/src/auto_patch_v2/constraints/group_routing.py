"""THE GROUPS THE ONE SEAT DOES NOT SEAT, routed by class before it (spec
``one-seat-b1b-20261204`` R5; owner RULINGS 2026-12-04a (5)/(6), 12-04c).

A group takes no seat, no pin and no publication when it holds

* a CUT long connector (12-04c: the bridge code skews it to its buildings;
  ``group_seat._groups`` already parts it out as a group of its own), or
* a SOFT group (12-04a (6), 12-03d: vegetation and other card-only
  groups keep their own ground, ``airport.soft_group``), or
* a part of a member another rule seats whole -- a terrain-adapted frame
  (#1726) the terrain grades to -- or a part ε-touching one in its own
  unit (``adapted_riders.touching_adapted``: the object stage's
  ``partition.adapted_frame_pids``, which the filtered partition carries
  only at the rebake plan).

What the hook can read of those members is the PLANAR half of the rebake
inputs' ``exclude`` (``pipeline/rebake_inputs._rebake_inputs``): the
structure families (door wells, sunken roads, wall corridors), the basins,
the trench objects' floors (``airport/object_floor``) and the terrain-
shaped decks (``airport/terrain_shaped``).  The storey and underside seats
the solved surface admits are read after the solve and are not here."""
from __future__ import annotations

import typing as _t

__all__ = ["EXCLUDED_SOURCES", "routed_groups"]

#: the planar structure sources whose objects are never re-seated by a group
EXCLUDED_SOURCES = ("door", "sunken_road", "wall_corridor")


def _excluded_members(planar: _t.Any, airport: _t.Any) -> frozenset[str]:
    """The object ids (or resource paths) the hook knows another rule seats
    whole (module doc)."""
    from ..airport import object_floor as _of
    from ..airport import terrain_shaped as _ts
    out = {str(oid) for tn in getattr(planar, "structures", ()) or ()
           if getattr(tn, "source", None) in EXCLUDED_SOURCES
           for oid in getattr(tn, "objects", ()) or ()}
    out |= {str(oid) for b in getattr(planar, "basins", ()) or ()
            for oid in getattr(b, "objects", ()) or ()}
    floors = tuple(getattr(planar, "object_floors", ()) or ())
    if floors:
        out |= {str(r["id"]) for r in _of.seat_records(floors)
                if r.get("seat") != _of.FRAME_SEAT}
    out |= {str(r["id"]) for r in _ts.seat_records(airport)}
    return frozenset(out)


def routed_groups(planar: _t.Any, airport: _t.Any, groups: _t.Mapping[int, int]
                  ) -> dict[int, str]:
    """``gid -> why`` (``adapted`` / ``soft``) of every group the one seat leaves
    to another rule (module doc)."""
    from ..airport.adapted_riders import touching_adapted
    part = getattr(airport, "partition", None)
    if part is None or not groups:
        return {}
    held = set(getattr(part, "adapted_frame_pids", ()) or ())
    ex = _excluded_members(planar, airport)
    mo = getattr(part, "member_object", None) or {}
    oids: set[str] = set()
    for ui, u in enumerate(part.units):
        for mi, m in enumerate(u.members):
            oid, path = mo.get((ui, mi), (m.id, getattr(m, "resource", None)))
            if str(oid) in ex or str(path) in ex:
                oids.add(str(oid))
                held.update(int(p.pid) for p in m.parts)
    if oids:
        held |= touching_adapted(part.units, mo, getattr(part, "contacts", ()) or (), oids)
    out = {groups[p]: "adapted" for p in sorted(held) if p in groups}
    return {**{g: "soft" for g in _soft_groups(part, groups)}, **out}


def _soft_groups(part: _t.Any, groups: _t.Mapping[int, int]) -> frozenset[int]:
    """The SOFT groups (12-04a (6)) as the object stage reads them
    (``placement_plan``: ``soft_group.soft_pids`` over its groups with the
    free-line law's solid test)."""
    from ..airport import soft_group as _soft
    from ..airport.free_line import free_law
    return frozenset(groups[p] for p in _soft.soft_pids(part, groups, free_law().solid)
                     if p in groups)
