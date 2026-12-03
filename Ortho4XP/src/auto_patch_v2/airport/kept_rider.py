"""A PLACEMENT RIDING A CARRIER KEPT ON ITS AUTHORED ROW IS KEPT THERE TOO
(#2377, owner sim read of 1.0.608: PHLI's building whose roof "is angled
differently than the walls so it's tipping and leaving a gap").

One building authored as several objects on ONE DSF point (walls, roof,
doors, glass).  The roof and doors were KEPT whole on their authored row
(``authored_seat_lands``): X-Plane drapes them at the terrain under that
point and, their authored files carrying ``TILTED``, tilts them to its
normal.  The walls and the glass, CARRIED by the roof or the doors
(``placement_file._carried_file``, "[carrier kept whole on its authored
row]"), were WRITTEN: their files at the carrier BODY's anchor -- another
point, another terrain height -- and stripped of ``TILTED``
(``obj8_split.SEAT_OWNED_DIRECTIVES``, #232).  The pieces of one building
then stood at two heights and two attitudes.

The rule, ONE pass over the FINAL records (after the split bar, which
joins a carried placement whole): a written record EVERY body of which
rides (``merged_into``) a file kept on the authored row of the SAME point
-- a kept placement's own resource, or a body of a record this pass kept
-- is kept on its authored row too, reason :data:`REASON`.  Its carrier's
seat is its seat: one point, one terrain reading, the author's own
attitude for every piece.  A rider at another point, or with any body of
its own ground, is left as written.  Nothing here names an airport, a pack
or a resource.
"""
from __future__ import annotations

import typing as _t

__all__ = ["REASON", "keep_riders"]

#: the kept reason
REASON = "rides_kept_carrier"


#: one point = the DSF's own precision (shared with ``hung_rows``)
from .hung_rows import _point as _at  # noqa: E402


def keep_riders(splits: _t.Sequence[_t.Any], kept: list, whole: list,
                plan: _t.Any, counts: dict,
                tilted_whole: "list | None" = None) -> list:
    """``splits`` less the records kept here (module doc), each appended to
    ``kept`` and ``whole`` and counted ``rides_kept_carrier``."""
    from .placement_file import _note_tilted_kept_whole
    from .placement_record import Kept
    files: set[tuple[tuple[float, float], str]] = {
        (_at(r), str(r.resource)) for r in whole}
    members = {m.id: m for u in plan.units for m in u.members}
    out = list(splits)
    moved = True
    while moved:
        moved = False
        rest = []
        for rec in out:
            at = _at(rec)
            if rec.bodies and all(b.merged_into and (at, str(b.merged_into)) in files
                                  for b in rec.bodies):
                kept.append(Kept.of(rec, rec.placement_id, rec.resource, REASON))
                whole.append(rec)
                files.add((at, str(rec.resource)))
                files.update((at, str(b.new_resource)) for b in rec.bodies)
                counts["kept"] = counts.get("kept", 0) + 1
                counts[REASON] = counts.get(REASON, 0) + 1
                counts["split"] = counts.get("split", 0) - 1
                counts["files"] = counts.get("files", 0) - (len(rec.files) or len(rec.bodies))
                m = members.get(rec.placement_id)
                if m is not None and tilted_whole is not None:
                    _note_tilted_kept_whole(m, counts, tilted_whole, rec.index)
                moved = True
            else:
                rest.append(rec)
        out = rest
    return out
