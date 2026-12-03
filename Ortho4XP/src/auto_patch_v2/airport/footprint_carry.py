"""§16g (3)/(11) THE UNIT CARRY AND THE UNIT'S CONTENTS — the carry
machinery split out of ``footprint_unit`` (issue #303: that file passed
the 1,500-line split point again, after the ``footprint_seats`` split of
issue #104 / RULINGS 2026-09-13bz).

No behaviour of its own.  The unit carry and the contents seat it held
(issues #31, #10, #289, #290) were deleted by the grouping stage 3 (owner
RULINGS 2026-12-02a V6: a body is the placement x group, seated by its
group's zero); what is left is the :class:`UnitCarry` record, the owner's
railway carve-out :func:`is_connector_length` (09-18s) and the counts
keys the instruments read.  ``footprint_unit`` re-exports every name.
"""
from __future__ import annotations

import dataclasses as _dc
import math as _math

from .placement_contact import m_per_deg_exact

__all__ = ["UNIT_CARRY", "UNIT_CARRY_BOXES_MAX", "CONTENTS_SEAT",
           "UnitCarry", "is_connector_length"]


#: issue #31 (§16g (11), the owner's SPJC read of 2026-09-30y: "the
#: terminal ... separating from its jetways"): the reason a FOOTLESS
#: placement carried by its own FOOTPRINT UNIT records, and the counts
#: key both instruments read.  §16 (3)'s ``footless_own_ground`` keeps
#: only the footless pieces no unit of the plan admits.
UNIT_CARRY = "footless_carried_by_unit"

#: issue #31: the unit's own part boxes are read at this stride cap when
#: the frontage question is asked of one — the same bound
#: ``FAMILY_CONTACTS_MAX`` puts on a unit's contacts, for the same
#: reason (a 1,000 m terminal publishes tens of thousands of parts and
#: the answer does not depend on reading every one of them).
UNIT_CARRY_BOXES_MAX = 4000


@_dc.dataclass(frozen=True)
class UnitCarry:
    """issue #31: one footless piece's CARRIER, where the carrier is its
    §16g FOOTPRINT UNIT rather than a footed body of it.

    ``zero_z`` is the unit's DATUM — the one zero §16g (2) gives every
    member, which after #174/#182 is the composed unit's origin plane
    ``p0``: a pad plane, a deck's abutment datum, or the median ground
    under the unit's contacts.  ``why`` is the sentence the anchor's
    reason carries, so the record names the carrier the law chose."""

    unit: str
    zero_z: float
    where: str
    source: str
    why: str


def is_connector_length(box: "tuple[float, float, float, float] | None",
             span_max_m: float) -> bool:
    """The owner's railway carve-out (09-18s), read on a plan box: a
    piece whose plan diagonal reaches ``span_max_m`` is the CONNECTOR
    class, never bound rigidly to one unit's datum.  0 disarms."""
    if span_max_m <= 0.0 or box is None:
        return False
    ml, mo = m_per_deg_exact(0.5 * (box[0] + box[2]))
    return _math.hypot((box[2] - box[0]) * ml,
                       (box[3] - box[1]) * mo) >= span_max_m


def _is_connector_row(row: "tuple | None") -> bool:
    """Does a plan-wide row (``footprint_seats.plan_wide_seats``) name a
    §16g (6) CONNECTOR — two distinct ends, or the plan's ``cut``
    verdict?"""
    if not row:
        return False
    if len(row) > 6 and row[6] == "cut":
        return True
    pair = row[4] if len(row) > 4 else None
    return bool(pair) and len(pair) == 2 and pair[0] != pair[1]


#: the count of carried bodies :func:`contents_seat` moved off a carrier
#: standing at another level onto their own unit's datum
CONTENTS_SEAT = "contents_rerouted_to_unit"

