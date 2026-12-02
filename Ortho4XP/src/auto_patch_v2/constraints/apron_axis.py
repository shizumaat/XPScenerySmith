"""AN APRON BESIDE A YIELDED CODE-1 RUNWAY IS PRICED ON THAT RUNWAY'S AXES
(owner RULINGS 2026-12-01h (1), issue #2274; amends 2026-11-25b (3) and
2026-10-10j for code-1 runways; spec
``.harness/findings/tffj-slope-20261201/SPEC-apron.md`` A1).

Owner, verbatim (answer 1 of four): "Yes" -- an apron tied to a yielded
code-1 runway on credible lidar is limited ALONG the runway by the runway's
grade and ACROSS it by the runway's transverse limit, not by one
all-direction cap.

THE GATE (:func:`runway_axes`, the derivation site; read by
``runway_yield.derive_taxi`` and nowhere else): a runway that YIELDED, of
ICAO code number 1, carrying no junction flats (a steep runway's aprons are
terraced, 2026-10-26n), at an airport whose inset is credible lidar
(``law/inset_class.lidar_credible``; 2026-11-25b (1)'s class).  Its axis is
the line between its two ends; ``cross`` its own transverse limit
(``rulesets.runway.transverse_max`` for its code); ``ceiling`` the 29ac
pavement fallback.

THE READING (:func:`axis_cap`, ONE reader for the generator
``constraints/apron``, v2 verify ``verify/within`` and the census
``tools/check_grade``): a hard apron pair priced at the face's yielded
``cap`` may differ by ``cap * |ds| + cross * |dt|``, ``s`` along the axis,
``t`` across it -- never less than ``cap`` times its length (a lift only)
and never over ``ceiling``.  The taxi family keeps its caps; nothing here
touches a runway row."""
from __future__ import annotations

import math
import typing as _t

from ..law import Law
from ..law.inset_class import lidar_credible
from ..law.tables import pavement_fallback_cap, role_cap

__all__ = ["axis_cap", "runway_axes"]

#: the code number whose aprons follow the runway's axes (the ruling's class)
_CODE = 1


def runway_axes(yielded: _t.Mapping[str, _t.Any], law: Law, airport: _t.Any
                ) -> dict[str, tuple[float, float, float, float]]:
    """Runway ref -> ``(ux, uy, cross, ceiling)`` for every runway of
    ``yielded`` (``runway_yield.RunwayCap`` records) the gate admits
    (module doc); empty off credible lidar."""
    if airport is None or not lidar_credible(airport, law):
        return {}
    ceiling = pavement_fallback_cap(law)
    out: dict[str, tuple[float, float, float, float]] = {}
    for rw in getattr(airport, "runways", ()) or ():
        rc = yielded.get(rw.id)
        if rc is None or not rc.yielded or rc.junctions or rc.code_number != _CODE:
            continue
        cap = role_cap(law, "runway", rc.code_number, rc.code_letter)
        (xa, ya), (xb, yb) = rw.ends[0].xy, rw.ends[1].xy
        L = math.hypot(xb - xa, yb - ya)
        if cap is None or L <= 0.0:
            continue
        out[rw.id] = ((xb - xa) / L, (yb - ya) / L, float(cap.transverse), ceiling)
    return out


def axis_cap(cap: float, axis: _t.Sequence[float], dx: float, dy: float) -> float:
    """The cap a pair ``(dx, dy)`` apart, priced at ``cap``, takes on the
    runway ``axis`` ``(ux, uy, cross, ceiling)`` (module doc)."""
    ux, uy, cross, ceiling = (float(q) for q in axis)
    d = math.hypot(dx, dy)
    if d <= 0.0:
        return cap
    ds, dt = abs(dx * ux + dy * uy), abs(dy * ux - dx * uy)
    return max(cap, min(ceiling, (cap * ds + cross * dt) / d))
