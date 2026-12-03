"""A GROUP PARTLY KEPT AND PARTLY WRITTEN IS WRITTEN WHOLE (owner RULINGS
2026-12-03b; #2377, #232).

One object group (the footprint view's, ``footprint_view.group_seats``) is
authored as several placements -- walls, roof, doors, glass.  A placement
whose every body would land on its authored seat is KEPT on its authored
row (``placement_file._cut_and_file``, ``authored_seat_lands``; a one-body
placement, ``one_body``): X-Plane drapes it at the terrain under its
point and, its authored file carrying ``TILTED``, tilts it to that
normal.  The WRITTEN pieces of the same group stand at the group's one
zero, ``TILTED`` stripped (``obj8_split.SEAT_OWNED_DIRECTIVES``) -- the
roof then tipped off the walls (PHLI 1.0.608).

The rule: when any piece of a group is written, every piece of it is
written -- one seat, the group's zero (``group_anchor``, ``touch_seat``),
no seat directive.  The terrain is not touched here: the pads were
solved under each foot before the stage, so a stepped bottom keeps its
stepped pads.

:func:`kept_in_written_groups` reads the cut records once, after the
per-unit cut and before the passes over the final bodies: the KEPT
placements sharing a group with a written body, carrying one or riding
one (``merged_into`` naming the file at the rider's own point: one OBJ
placed at many points is many carriers), closed over what writing them
opens.  ``placement_plan.build_splits`` takes them out of the kept lists
(:func:`release`), cuts and files each as written, and every rider that
named a released carrier's authored file names the file its slot was
written as (:func:`follow_carriers`).  A placement the cut itself keeps
whole (an error, an ANIM it cannot part) stays kept.  Nothing here names
an airport, a pack or a resource.
"""
from __future__ import annotations

import typing as _t

#: one point = the DSF's own precision (shared with ``hung_rows``)
from .hung_rows import _point as _at

__all__ = ["follow_carriers", "kept_in_written_groups", "release"]

#: the rider's reason names a carrier kept whole (``placement_file._carried_file``)
_KEPT_NOTE = " [carrier kept whole on its authored row]"


def _reach(rec: _t.Any, root_of: _t.Callable[[_t.Any], "str | None"]
           ) -> tuple[set[str], set[tuple[tuple, str]]]:
    """``rec``'s groups, and the files its bodies ride at its point."""
    at = _at(rec)
    return ({r for b in rec.bodies if (r := root_of(b)) is not None},
            {(at, str(b.merged_into)) for b in rec.bodies
             if getattr(b, "merged_into", "")})


def _files(rec: _t.Any) -> set[tuple[tuple, str]]:
    """The files ``rec`` is named by at its point: its resource, its bodies'."""
    at = _at(rec)
    return {(at, str(rec.resource))} | {(at, str(b.new_resource)) for b in rec.bodies
                                        if getattr(b, "new_resource", "")}


def kept_in_written_groups(splits: _t.Sequence[_t.Any], whole: _t.Sequence[_t.Any],
                           root_of: _t.Callable[[_t.Any], "str | None"]
                           ) -> frozenset[str]:
    """The placement ids of ``whole`` (the kept records) one of whose
    bodies is in a group a body of ``splits`` (the written records) is in,
    whose file a written body of the same point rides, or one of whose
    bodies rides a written file -- closed: a kept record so written writes
    its own groups, carriers and riders in turn."""
    roots: set[str] = set()
    rides: set[tuple[tuple, str]] = set()
    files: set[tuple[tuple, str]] = set()
    for rec in splits:
        g, r = _reach(rec, root_of)
        roots |= g
        rides |= r
        files |= _files(rec)
    left = [(rec.placement_id, _files(rec), *_reach(rec, root_of)) for rec in whole]
    out: set[str] = set()
    grew = True
    while grew:
        grew = False
        for pid, own, g, r in left:
            if pid not in out and (own & rides or r & files or g & roots):
                out.add(pid)
                roots |= g
                rides |= r
                files |= own
                grew = True
    return frozenset(out)


def release(ids: frozenset[str], kept: list, whole: list, tilted_whole: list,
            counts: dict) -> list:
    """The records of ``whole`` named by ``ids``, taken (in place) out of
    ``kept``, ``whole`` and ``tilted_whole`` and out of the kept counts."""
    out = [r for r in whole if r.placement_id in ids]
    idx = {r.index for r in out}
    for k in [k for k in kept if k.placement_id in ids]:
        kept.remove(k)
        counts["kept"] = counts.get("kept", 0) - 1
        counts[k.reason] = counts.get(k.reason, 0) - 1
    whole[:] = [r for r in whole if r.placement_id not in ids]
    n = len(tilted_whole)
    tilted_whole[:] = [t for t in tilted_whole if t[0] not in idx]
    if n > len(tilted_whole):
        counts["tilted_kept_whole"] = counts.get("tilted_kept_whole", 0) - (n - len(tilted_whole))
    counts["written_group_placements"] = len(out)
    return out


def follow_carriers(splits: list, start: int,
                    slots: _t.Mapping[tuple[str, int], tuple[str, int]],
                    counts: dict) -> list:
    """``splits`` with every rider of a carrier written from ``start`` on
    (:func:`release`) naming the file its carrier SLOT (``slots``: rider
    ``(placement, body)`` -> ``(carrier placement, slot)``) was written as."""
    import dataclasses as _dc
    files = {(r.placement_id, b.body_id): str(b.new_resource)
             for r in splits[start:] for b in r.bodies}
    one = {r.placement_id: str(r.bodies[0].new_resource)
           for r in splits[start:] if len(r.bodies) == 1}
    out, n = [], 0
    for rec in splits:
        bodies, k = [], n
        for b in rec.bodies:
            slot = slots.get((rec.placement_id, b.body_id))
            new = (files.get(slot) or one.get(slot[0])) if slot is not None else None
            if new is not None and not b.merged_into_written:
                a = _dc.replace(b.anchor, reason=b.anchor.reason.replace(_KEPT_NOTE, ""))
                b = _dc.replace(b, merged_into=new, merged_into_written=True, anchor=a)
                n += 1
            bodies.append(b)
        out.append(_dc.replace(rec, bodies=tuple(bodies)) if n > k else rec)
    if n:
        counts["written_group_riders"] = n
    return out
