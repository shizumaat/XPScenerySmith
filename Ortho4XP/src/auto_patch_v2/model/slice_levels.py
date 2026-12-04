"""THE LEVEL OF EVERY PAD SLICE, as the seat reads it (owner RULINGS
2026-12-04f; spec ``one-seat-mechanism-20261204`` §6 B2).

``planar/underside_slices`` cuts a pad at its group's flat underside levels
(``airport/underside_levels``) and records each slice's authored level in
``Registries.underside_levels``; this is the record's reading for the
constraint stages -- which key on no airport module.  :func:`levels_of` is
``pad key -> y``, the one level the seat (``constraints/group_pads``) reads
for a sliced pad; a slice's record in ``Registries.landings`` is of kind
:data:`UNDERSIDE_KIND`: pinned by the seat at ``z0 + y``; one the seat does
not pin stands at its held block's level (``constraints/platform.
landing_rows``); never a frontage ramp's landing; a riser's level in
``constraints/riser``.  Nothing here names a pack, an object or an airport.
"""
from __future__ import annotations

import typing as _t

__all__ = ["UNDERSIDE_KIND", "levels_of"]

#: the ``kind`` of a slice's record in ``Registries.landings``
UNDERSIDE_KIND = "underside_level"


def levels_of(planar: _t.Any) -> dict[str, float]:
    """``pad key -> authored y`` of every pad the planar stage sliced, the
    pad's own level and each slice's (``Registries.underside_levels``)."""
    reg = getattr(planar, "registries", None)
    return dict(getattr(reg, "underside_levels", None) or {})
