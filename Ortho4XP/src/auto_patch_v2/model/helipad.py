"""THE HELIPAD PAD — its identity and footprint (#2324, owner 2026-11-29T15:50Z:
"a row of helipads, each graded flat ... descending gently down the hill").

An apt.dat row-102 helipad is a pad: ONE level over its length x width,
turned to its heading, at its own height — a row of pads on a slope steps
with the ground, never forced to one level.  ``airport/load`` mints each
one as a pavement whose id carries :data:`HELIPAD_PREFIX`; every reader of
the pad names it through :func:`is_helipad_ref`:

* ``classify/sources`` — a helipad on or touching a page is stand evidence
  (as a 1300 startup is): the page is never a strip or a car park, and the
  pad's own page is apron;
* ``classify/sources.object_body_cuts`` — a pad cuts at its own boundary,
  so it is its own face (unless §41 (1) encloses it in a mapped page);
* ``classify/reachability`` — a face a pad touches is never beyond
  aircraft reach (a helicopter reaches its pad by air);
* ``constraints/helipad`` — each pad's vertices are one ``Flat`` group.

In the ``model`` layer so ``classify`` and ``constraints`` both read it
(the ``model/hard_plane`` pattern, issue #84).
"""
from __future__ import annotations

import math

from .airport import Surface

__all__ = ["HELIPAD_PREFIX", "is_helipad_ref", "helipad_ref", "helipad_ring",
           "helipad_rings", "helipad_surface"]

#: the pavement-id prefix ``airport/load`` gives a row-102 helipad
HELIPAD_PREFIX = "helipad:"


def is_helipad_ref(ref: str | None) -> bool:
    """Does this pavement / cell / face ref name a helipad pad?"""
    return bool(ref) and str(ref).startswith(HELIPAD_PREFIX)


def helipad_ref(ref: str) -> str:
    """The pad a (possibly remainder-suffixed ``#k``) ref belongs to."""
    return str(ref).split("#", 1)[0]


def helipad_rings(airport) -> list[tuple[tuple[float, float], ...]]:
    """The footprint ring of every helipad pad ``airport`` carries."""
    return [p.outer for p in getattr(airport, "pavements", ()) or ()
            if is_helipad_ref(p.id) and len(p.outer) >= 3]


def helipad_ring(xy: tuple[float, float], heading_deg: float, length_m: float,
                 width_m: float) -> tuple[tuple[float, float], ...]:
    """The pad's footprint in the frame (metres, x east, y north): a
    ``length_m`` x ``width_m`` rectangle centred on ``xy``, its length
    along ``heading_deg`` (true, clockwise from north), counter-clockwise."""
    h = math.radians(heading_deg)
    ux, uy = math.sin(h) * length_m / 2.0, math.cos(h) * length_m / 2.0
    px, py = math.cos(h) * width_m / 2.0, -math.sin(h) * width_m / 2.0
    x, y = xy
    ring = ((x - ux - px, y - uy - py), (x + ux - px, y + uy - py),
            (x + ux + px, y + uy + py), (x - ux + px, y - uy + py))
    area2 = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1], strict=True))
    return ring if area2 > 0 else ring[::-1]


def helipad_surface(code: int, normalise) -> Surface | None:
    """The surface a pad is graded as: a pad is graded whatever its
    texture (a TRANSPARENT pad is drawn over the ground it levels, so it
    grades as concrete); a WATER pad is not ground and mints no pad."""
    s = normalise(code)
    if s == Surface.WATER:
        return None
    return Surface.CONCRETE if s == Surface.TRANSPARENT else s
