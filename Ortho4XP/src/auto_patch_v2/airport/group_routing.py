"""THE ONE SEAT'S GROUPS, AND THE GROUPS IT DOES NOT SEAT, routed by class
before it (spec ``one-seat-b1b-20261204`` R5; owner RULINGS 2026-12-04a
(5)/(6), 12-04c).  Read by the seat (``constraints/group_seat``) and, before
the arrangement, by the pad slicer (``planar/low_slices``, spec
``one-seat-b2b-20261204`` C4): one reading of which groups there are and
which take no seat, so a routed group gets no slice (seat before slice).

THE GROUPS (:func:`seat_groups`): the footprint view's groups with every CUT
connector parted out as a group of its own (12-04c); free lines in none.

A group takes no seat, no pin and no publication when it holds

* a CUT long connector (12-04c: the bridge code skews it to its buildings;
  :func:`seat_groups` already parts it out as a group of its own), or
* a SOFT group (12-04a (6), 12-03d: vegetation and other card-only
  groups keep their own ground, ``airport.soft_group``).

THE ADAPTED PARTS (:func:`adapted_pids`; owner RULINGS 2026-12-04k (1): no
group is routed out of the one seat for them).  A part of a member another
rule seats whole -- a terrain-adapted frame (#1726) the terrain grades to --
or a part epsilon-touching one in its own unit (``adapted_riders.
touching_adapted``: the object stage's ``partition.adapted_frame_pids``,
which the filtered partition carries only at the rebake plan) adapts per
part (12-04a (6)); its group is seated and sliced like any other, and those
parts' underside maps and part ids are left out of the group's contacts and
its seat.

What the hook can read of those members is the PLANAR half of the rebake
inputs' ``exclude`` (``pipeline/rebake_inputs._rebake_inputs``): the
structure families (door wells, sunken roads, wall corridors), the basins,
the trench objects' floors (``airport/object_floor``) and the terrain-
shaped decks (``airport/terrain_shaped``).  The storey and underside seats
the solved surface admits are read after the solve and are not here."""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

__all__ = ["EXCLUDED_SOURCES", "SeatPlan", "adapted_pids", "routed_groups", "seat_groups",
           "seat_plan"]

#: the planar structure sources whose objects are never re-seated by a group
EXCLUDED_SOURCES = ("door", "sunken_road", "wall_corridor")


def seat_groups(airport: _t.Any, law: _t.Any) -> "tuple[dict[int, int], frozenset[int]]":
    """``(pid -> gid, connector gids)``: THE OBJECT STAGE'S GROUPS
    (``footprint_view.cut_view``, so A1 and this seat name the same groups):
    each CUT connector, a long thin one with its supports
    (``connector_track``, 12-04c/g), parted out as its own group; free lines
    left out (12-04d)."""
    from . import footprint_connector as _fcv
    from . import footprint_view as _fv
    from ..law.tables import footprint_touch_m
    part = getattr(airport, "partition", None)
    if getattr(part, "footprint", None) is None:
        return {}, frozenset()
    groups, decks = _fv.plan_groups(part), frozenset()
    if any(not v.solid for v in _fcv.verdicts_of(part) or ()):
        span = float(law.tables.structures.placement.connector_span_m)
        groups, decks = _fv.cut_view(part, groups, span, footprint_touch_m(law))
    groups = {p: g for p, g in groups.items() if g != _fv.FREE}
    return groups, frozenset(g for g in set(groups.values()) if _fv.group_root(g) in decks)


def _excluded_members(planar: _t.Any, airport: _t.Any) -> frozenset[str]:
    """The object ids (or resource paths) the hook knows another rule seats
    whole (module doc)."""
    from . import object_floor as _of
    from . import terrain_shaped as _ts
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


def adapted_pids(planar: _t.Any, airport: _t.Any) -> frozenset[int]:
    """The part ids that adapt per part (module doc, THE ADAPTED PARTS)."""
    from .adapted_riders import touching_adapted
    part = getattr(airport, "partition", None)
    if part is None:
        return frozenset()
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
    return frozenset(int(p) for p in held)


def routed_groups(planar: _t.Any, airport: _t.Any, groups: _t.Mapping[int, int]
                  ) -> dict[int, str]:
    """``gid -> why`` (``soft``) of every group the one seat leaves to
    another rule (module doc); ``planar`` is not read (12-04k (1))."""
    part = getattr(airport, "partition", None)
    if part is None or not groups:
        return {}
    return {g: "soft" for g in _soft_groups(part, groups)}


@_dc.dataclass(frozen=True)
class SeatPlan:
    """THE ONE READING the slicer and the seat share: ``groups`` (pid ->
    gid), the groups that take no seat (``skip``: cut connectors and routed
    groups, ``routed`` gid -> why) and the parts that adapt per part
    (``adapted``)."""

    groups: _t.Mapping[int, int]
    skip: frozenset[int]
    routed: _t.Mapping[int, str]
    connectors: frozenset[int]
    adapted: frozenset[int]


def seat_plan(planar: _t.Any, airport: _t.Any, law: _t.Any) -> SeatPlan:
    """The groups, their routing and the adapted parts (:class:`SeatPlan`);
    ``planar`` needs only ``structures``, ``basins`` and ``object_floors``
    (the planar stage passes them before its arrangement, spec one-seat-b2b
    C4)."""
    groups, conn = seat_groups(airport, law)
    routed = routed_groups(planar, airport, groups)
    return SeatPlan(groups, conn | frozenset(routed), routed, conn,
                    adapted_pids(planar, airport) if groups else frozenset())


def _soft_groups(part: _t.Any, groups: _t.Mapping[int, int]) -> frozenset[int]:
    """The SOFT groups (12-04a (6)) as the object stage reads them
    (``placement_plan``: ``soft_group.soft_pids`` over its groups with the
    free-line law's solid test)."""
    from . import soft_group as _soft
    from .free_line import free_law
    return frozenset(groups[p] for p in _soft.soft_pids(part, groups, free_law().solid)
                     if p in groups)
