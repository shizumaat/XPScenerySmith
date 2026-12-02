"""#1884 round 2 (A): A BUILDING AUTHORED ON ITS AUTHOR'S TERRAIN STANDS
ON OURS — the terrain-carried base.

A pack author who raised a hilltop house to HIS terrain drew its walls
starting 33.6 m over the placement's zero (LOWS, ``domiki_lows_14`` at
47.74974, 13.00860: 48 houses share one datum 435.51 m; the hill under
this one reads 474.5 m).  Every wall of it is ELEVATED (§13 (1):
``base_y`` above ``[rebake] elevated_base_m`` in the frame), nothing of
the placement stands under it, so §16 (3) wrote it on the ground under
its own footprint with its AUTHORED y kept — the whole house 33.6 m in
the air — and its unit (``fu:1:263``) took a zero of ``ground − 0``.

A walled structure authored in the air over NOTHING whose rigid
placement would not even clear our ground is the author's terrain
profile, not a lift: its walls' lowest plane ``b`` is its base.  The
WITNESS — (1), (2) and (4), else nothing changes (owner RULINGS
2026-11-13r: "if there's any doubt, objects stay with their group where
the author placed them"):

1. every WALLED part (not a line, not scatter, not a deck's or a plate's,
   solid height at least ``[placement] chain_min_height_m``) is in the
   air: its ``base_y`` above ``elevated_base_m``; ``b`` is the lowest
   plane of those bases (``footprint_unit``'s :data:`PLANE_SHARE` of
   them within :data:`AUTHOR_GROUND_M`);
2. the frame carries no authored lift (a lifted frame stands on its
   author's ground already, ``footprint_unit._wall_base``);
3. (MEASURED, no longer a gate) the MARGIN ``frame_zero + b − G``:
   ``frame_zero`` the zero X-Plane stands the rigid row at
   (``adapted_riders.frame_zero``) and ``G`` the median design surface
   under the walled parts (LOWS: 435.51 + 33.6 − 471.6 = −2.5).  The spec
   (§3 A) refused a base that clears our ground by more than
   ``elevated_base_m``; the owner REJECTED that (RULINGS 2026-11-13y (2):
   "A building can't be completely in the air, there must either be some
   structure or terrain supporting it"), then AMENDED it (RULINGS
   2026-11-14a (1)): 13y's reading would have dropped 166 pieces at 14
   airports that stand on structure the reader cannot see (CYYZ Terminal
   1, EDDF street lights on elevated roads, ...), so a base that clears our
   ground keeps §16 (3)'s own ground with its authored y and is counted
   (``terrain_carried_refused_over_ground``; ``[placement]
   terrain_base_over_ground = false``, the list in
   ``docs/findings/1884-in-air-pieces.md``); ``true`` is 13y's reading
   (``terrain_carried_over_ground``).  AMENDED again (RULINGS 2026-11-14c
   (1), LOWS ``domiki_lows_13`` 35.1 m in the air on a base 1.50 m over our
   ground): a base within ``[placement] terrain_base_within_m`` over our
   ground is seated on our terrain like one at or under it
   (``terrain_carried_within_ground``); above it 14a (1) stands -- for
   PIECES: a BUILDING (5) stands on our terrain at any margin (#2077 rule
   C, ``terrain_carried_building_over_ground``);
4. nothing carries it: the caller asks only where the carrier search
   found nothing (``placement_file._own_ground_file``) or the unit has no
   foot at all (``footprint_unit._wall_base``'s footless branch) — and NO
   STRUCTURE STANDS UNDER IT (:func:`_supported`): no part outside it whose
   plan box overlaps a wall's and which, in the same frame, reaches from
   below its base plane up to it -- under a BUILDING (5), a part itself IN
   THE AIR (no foot, its base over ``elevated_base_m``) only where the
   FOOTPRINTS overlap
   (#2250, :func:`_shares_ground`: a rotated house's box overlaps the next
   house down the hill, itself on the author's terrain, and 132 of LGKR's
   hillside houses kept their authored y over the ground, up to 143 m up;
   an upper storey beside a part that stands on the ground is doubt and
   keeps its box, LOWS ``domiki_lows_34``, and so does a piece -- KTUL's
   terminal columns over their floor slab) -- and no part of ANOTHER frame
   overlapping at all (two frames' heights are doubt, 13r).  MEASURED at LOWS
   (``domiki_lows_34`` 47.7920, 12.9888): an upper storey authored at
   y +3.8 on its own ground floor is a unit with no foot of its own, and
   without this test 13y's reading dropped it 3.97 m through that floor.
   Its OWN pieces count too: a body or unit any of whose parts (walled or
   not) has a foot, or reaches more than ``split_tol_m`` under the base
   plane, stands on them (the census: a floatplane's fuselage over its
   floats, a DC-3's over its wheels — seated by the fuselage they sank).
5. (#2077 rule C, owner 2026-11-15T05:46Z: "a building with nothing
   carrying it but our terrain stands on our terrain however far its base
   is from it") it is a BUILDING: its walled parts' union plan box covers
   at least ``[placement] terrain_building_min_area_m2`` with its shorter
   side at least ``terrain_building_min_side_m`` -- a house, never a
   street light, a pole, a sign, a fence or a jetway connector (the 42
   pieces 13y's reading moved at 9 airports,
   ``docs/findings/1884-in-air-pieces.md``, are kept by 14a (1)).

A piece with no walled part (a roof, a canopy) and no carrier keeps
§16 (3)'s own ground with its authored y (13y (3)) — UNLESS IT RESTS ON
A BODY THIS WITNESS SEATS (#2077, RULINGS 2026-11-13y (4): an object
overlapping another moves with it).  LOWS ``domiki_lows_37`` b21 is the
roof of ``domiki_lows_13``'s house, another resource of the same frame:
its eaves overhang the walls (89 % of it over them, under S6's
``contents_min_fraction``), so no unit holds the pair and the carrier
search (footed bodies only) finds nothing.  14c put the walls on the
hill and left the roof at own ground + authored y, 40 m up.  The rider
(:func:`seat`'s non-walled branch) takes its HOST's seat — the same
anchor and ``y_zero`` the host's own call writes (:func:`with_hosts`
hands it the unit's own-ground bodies before the cut, so the answer does
not depend on which member is cut first): a carrier-less, footless body
whose plan overlaps a walled part of an own-ground body of its frame
and whose lowest base lies within that body's walled span
(``split_tol_m`` either side).  Among several the host whose top is
nearest the rider's base wins (§16c (4)'s rest-on order).  NO LAW CONSTANT LIVES HERE: the keys are
``[placement]``'s and ``[rebake]``'s, the plane constants
``footprint_unit``'s.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import typing as _t

from . import anchor_rule as _ar
from .footprint_unit import AUTHOR_GROUND_M, PLANE_SHARE

__all__ = ["TerrainLaw", "TERRAIN_CARRIED", "law_of", "is_walled",
           "unit_base", "seat", "with_hosts"]

#: the anchor reason's mark (after §16 (3)'s own-ground stem, which every
#: regrouping pass still reads: a group the law finds is doubt, 13r)
TERRAIN_CARRIED = "base is the author's terrain"
_M_PER_DEG = 111_320.0


@_dc.dataclass(frozen=True)
class TerrainLaw:
    """What the witness reads (module doc)."""

    surface: _ar.Surface
    authored: tuple = ()           # ``adapted_riders.authored_zeros``
    wall_min_m: float = 0.0        # ``[placement] chain_min_height_m``
    elevated_base_m: float = 0.0   # ``[rebake] elevated_base_m``
    split_tol_m: float = 0.0       # ``[placement] split_tol_m``
    #: every part of the plan: ``(pid, frame, base_y, top_y, box, part)``
    parts: tuple = ()
    #: ``[placement] terrain_base_over_ground`` (witness 3; 13y (2), 14a (1))
    over_ground: bool = False
    #: ``[placement] terrain_base_within_m`` (witness 3; 14c (1))
    within_m: float = 0.0
    #: #2077: the unit's own-ground bodies a rider may rest on —
    #: ``(parts, member, anchor, lift)`` (:func:`with_hosts`)
    hosts: tuple = ()
    #: ``[placement] terrain_building_min_area_m2`` / ``_min_side_m``
    #: (witness 5, #2077 rule C); 0 disarms it
    building_area_m2: float = 0.0
    building_side_m: float = 0.0


@_dc.dataclass(frozen=True)
class _Witness:
    """``b`` the walls' base plane, ``margin`` = frame zero + b − G."""

    b: float
    margin: float

    def over_ground(self, law: TerrainLaw) -> bool:
        """Would the rigid row stand the base clear over our ground (13y (2))?"""
        return self.margin > law.elevated_base_m


def law_of(surface: _ar.Surface, plan: _t.Any, wall_min_m: float,
           elevated_base_m: float, split_tol_m: float = 0.0
           ) -> "TerrainLaw | None":
    """The witness's law over ``plan``; ``None`` (disarmed) where either
    threshold is not positive."""
    if wall_min_m <= 0.0 or elevated_base_m <= 0.0:
        return None
    from .adapted_riders import authored_zeros
    parts = tuple((p.pid, _frame(u), float(p.base_y),
                   float(p.base_y) + float(getattr(p, "height_m", 0.0) or 0.0),
                   tuple(p.box), p)
                  for u in getattr(plan, "units", ()) for m in u.members
                  for p in m.parts if getattr(p, "box", None))
    from ..law import Law
    placement = Law.load().tables.structures.placement
    over = bool(getattr(placement, "terrain_base_over_ground", False))
    within = float(getattr(placement, "terrain_base_within_m", 0.0) or 0.0)
    return TerrainLaw(surface, authored_zeros(getattr(plan, "authored_seats", ())
                                              or ()),
                      float(wall_min_m), float(elevated_base_m), float(split_tol_m),
                      parts, over, within,
                      building_area_m2=float(getattr(
                          placement, "terrain_building_min_area_m2", 0.0) or 0.0),
                      building_side_m=float(getattr(
                          placement, "terrain_building_min_side_m", 0.0) or 0.0))


def with_hosts(law: "TerrainLaw | None", bodies: _t.Iterable[tuple]
               ) -> "TerrainLaw | None":
    """``law`` with the own-ground ``bodies`` — ``(parts, member, anchor,
    lift)``, every body of the unit the carrier search left on its own
    ground — that hold a walled part in the air (witness (1)'s
    prerequisite); a rider on one takes its seat (#2077, module doc)."""
    if law is None:
        return None
    hosts = tuple(
        (tuple(ps), m, tuple(a), float(lift or 0.0)) for ps, m, a, lift in bodies
        if any(is_walled(p, m, law.wall_min_m)
               and float(p.base_y) > law.elevated_base_m for p in ps))
    return _dc.replace(law, hosts=hosts)


def _frame(u: _t.Any) -> tuple:
    """A unit's frame key: its anchor and authored lift."""
    return (tuple(round(float(q), 9) for q in getattr(u, "anchor", ())),
            float(getattr(u, "agl_m", 0.0) or 0.0))


def _supported(walled: _t.Sequence[_t.Any], b: float, frame: tuple,
              own: _t.AbstractSet[int], law: TerrainLaw) -> bool:
    """_Witness (4)'s STRUCTURE test (module doc): does any part outside
    ``own`` overlap a wall of ``walled`` in plan and, in ``frame``, reach
    from under the base plane ``b`` up to it — or belong to another frame?"""
    walls = [p for p in walled if getattr(p, "box", None)]
    house = _is_building(walls, law)
    for pid, fr, base, top, bx, part in law.parts:
        over = [w for w in walls if pid not in own and _overlap(bx, tuple(w.box))]
        if not over:
            continue
        if fr != frame:
            return True
        if (base < b - law.split_tol_m and top >= b - AUTHOR_GROUND_M
                and (not house or getattr(part, "feet", ()) or base <= law.elevated_base_m
                     or any(_shares_ground(part, w, law.split_tol_m) for w in over))):
            return True
    return False


def _shares_ground(p: _t.Any, q: _t.Any, tol_m: float) -> bool:
    """Do two parts' FOOTPRINTS overlap in plan, by more than a joint
    ``tol_m`` wide?  A part without footprint rings is read by its box
    (doubt, 13r)."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    la0, lo0 = float(p.box[0]), float(p.box[1])
    k = _M_PER_DEG * math.cos(math.radians(la0))
    areas = []
    for part in (p, q):
        b = part.box
        rings = [r for r in (getattr(part, "rings", ()) or ()) if len(r) >= 3]
        rings = rings or [((b[0], b[1]), (b[0], b[3]), (b[2], b[3]), (b[2], b[1]))]
        areas.append(unary_union([
            Polygon([((float(o) - lo0) * k, (float(a) - la0) * _M_PER_DEG)
                     for a, o in r]).buffer(0) for r in rings]))
    return not areas[0].intersection(areas[1]).buffer(-0.5 * tol_m).is_empty


def _overlap(a: tuple, c: tuple) -> bool:
    return a[0] <= c[2] and a[2] >= c[0] and a[1] <= c[3] and a[3] >= c[1]


def is_walled(p: _t.Any, m: _t.Any, wall_min_m: float) -> bool:
    """_Witness (1)'s WALLED part: solid height ``>= wall_min_m``, not a
    line or scatter piece, not part of a deck or a plate."""
    if getattr(p, "line", False) or getattr(p, "scatter", False):
        return False
    if m is not None and (getattr(m, "deck_kind", "")
                          or getattr(m, "plate_y", None) is not None):
        return False
    return float(getattr(p, "height_m", 0.0) or 0.0) >= wall_min_m > 0.0


def _base_plane(bases: _t.Sequence[float]) -> float:
    """The lowest plane of ``bases``: the median of the lowest
    :data:`AUTHOR_GROUND_M` band holding :data:`PLANE_SHARE` of them."""
    v = sorted(bases)
    need = max(1, math.ceil(PLANE_SHARE * len(v)))
    j = 0
    for i in range(len(v)):
        while v[i] - v[j] > AUTHOR_GROUND_M:
            j += 1
        if i - j + 1 >= need:
            return v[(i + j) // 2]
    return v[len(v) // 2]


def _outline(p: _t.Any) -> list[tuple[float, float]]:
    """The part's base outline: its footprint rings, else its box corners."""
    pts = [(float(a), float(b)) for rg in (getattr(p, "rings", ()) or ())
           for a, b in rg]
    if pts:
        return pts
    b = p.box
    return [(b[0], b[1]), (b[0], b[3]), (b[2], b[1]), (b[2], b[3])]


def _witness(walled: _t.Sequence[_t.Any], anchor: _t.Sequence[float],
            lift: float, law: TerrainLaw) -> "_Witness | None":
    """Witnesses (1)-(2) over ``walled`` (a frame's walled parts) and the
    margin (3) — ``None`` where (1) or (2) fails or the surface reads
    nothing."""
    if not walled or float(lift or 0.0) != 0.0 or len(anchor) < 2:
        return None
    bases = [float(p.base_y) for p in walled]
    if min(bases) <= law.elevated_base_m:
        return None
    from .adapted_riders import frame_zero
    fz = frame_zero(law.surface, anchor, 0.0, law.authored)
    zs = [law.surface(a, b) for p in walled for a, b in _outline(p)]
    zs = [float(z) for z in zs if z is not None]
    if fz is None or not zs:
        return None
    b = _base_plane(bases)
    return _Witness(b, float(fz) + b - _ar._median(zs))


def unit_base(walled: _t.Sequence[_t.Any], anchor: _t.Sequence[float],
              lift: float, law: TerrainLaw, counts: "dict | None" = None,
              own: _t.Sequence[_t.Any] = ()) -> "float | None":
    """Site 1 (``footprint_unit._wall_base``'s footless branch): the
    unit's wall base ``b`` where the witness holds, else ``None``.
    ``own``: every part of the unit."""
    w = _witness(walled, anchor, lift, law)
    if w is None:
        return None
    if (_below(own, w.b, law)
            or _supported(walled, w.b, _frame_of(anchor, lift), {p.pid for p in own}, law)):
        _count(counts, "terrain_carried_refused_structure")
        return None
    if _over_refused(w, law, counts, walled):
        return None
    _count(counts, "terrain_carried_units")
    return w.b


def seat(parts: _t.Sequence[_t.Any], m: _t.Any, anchor: _t.Sequence[float],
         lift: float, law: TerrainLaw, counts: "dict | None" = None
         ) -> "tuple[float, float, float, float, float] | None":
    """Site 2 (``placement_file._own_ground_file``): ``(lat, lon, y_zero,
    surface_z, margin)`` for a body of ``parts`` (member ``m``, frame
    ``anchor``/``lift``) nothing carries — its walls' base ``b`` on the
    ground at the base-outline vertex anchor_rule's 11e (2) picks (the
    LOW SIDE where the ground under the base spreads more than
    ``split_tol_m``, else the vertex nearest the base's zero plane) — or
    ``None`` where the witness does not hold."""
    walled = [p for p in parts if is_walled(p, m, law.wall_min_m)]
    if not walled:
        return _rider(parts, anchor, lift, law, counts)
    w = _witness(walled, anchor, lift, law)
    if w is None:
        return None
    if (_below(parts, w.b, law)
            or _supported(walled, w.b, _frame_of(anchor, lift), {p.pid for p in parts}, law)):
        _count(counts, "terrain_carried_refused_structure")
        return None
    if _over_refused(w, law, counts, walled):
        return None
    cands = []
    for p in walled:
        if float(p.base_y) > w.b + AUTHOR_GROUND_M:
            continue
        for a, b in _outline(p):
            z = law.surface(a, b)
            if z is not None:
                cands.append((a, b, w.b, float(z)))
    if not cands:
        return None
    zero = _ar._median([c[3] - c[2] for c in cands])
    pick = min(cands, key=lambda c: (round(abs(c[3] - c[2] - zero), 6), c[0], c[1]))
    spread = max(c[3] for c in cands) - min(c[3] for c in cands)
    if spread > law.split_tol_m:
        pick = _ar._low_side_foot(cands, ())[0]
    _count(counts, "terrain_carried_bodies")
    return pick[0], pick[1], w.b, pick[3], w.margin


def _rider(parts: _t.Sequence[_t.Any], anchor: _t.Sequence[float], lift: float,
           law: TerrainLaw, counts: "dict | None"
           ) -> "tuple[float, float, float, float, float] | None":
    """#2077 (module doc): a non-walled body's HOST's seat, or ``None``."""
    boxes = [tuple(p.box) for p in parts if getattr(p, "box", None)]
    if not law.hosts or not boxes or any(getattr(p, "feet", ()) for p in parts):
        return None
    frame = _frame_of(anchor, lift)
    base = min(float(p.base_y) for p in parts)
    best = None
    for k, (hp, hm, ha, hl) in enumerate(law.hosts):
        if _frame_of(ha, hl) != frame:
            continue
        hw = [q for q in hp if is_walled(q, hm, law.wall_min_m)
              and getattr(q, "box", None)]
        if not any(_overlap(tuple(q.box), b) for q in hw for b in boxes):
            continue
        lo = min(float(q.base_y) for q in hw)
        top = max(float(q.base_y) + float(q.height_m or 0.0) for q in hw)
        if not lo - law.split_tol_m <= base <= top + law.split_tol_m:
            continue
        key = (round(abs(top - base), 6), k)
        if best is None or key < best[0]:
            best = (key, hp, hm, ha, hl)
    if best is None:
        return None
    host = seat(best[1], best[2], best[3], best[4], law, None)
    if host is not None:
        _count(counts, "terrain_carried_riders")
    return host


def _is_building(walled: _t.Sequence[_t.Any], law: TerrainLaw) -> bool:
    """Witness (5) (module doc): the walled parts' union plan box is a
    building's -- at least ``building_area_m2`` with its shorter side at
    least ``building_side_m``; False when disarmed.  The box is the
    smallest rectangle, at any heading, around the parts' footprint
    outlines (:func:`_outline`, ``(lat, lon)``): an axis-aligned box of a
    thin sign at 45 degrees would read as a house."""
    if law.building_area_m2 <= 0.0 or not walled:
        return False
    pts = sorted({(round(float(a), 9), round(float(b), 9)) for p in walled
                  for a, b in _outline(p)})
    if len(pts) < 3:
        return False
    from shapely.geometry import MultiPoint
    lat0 = sum(a for a, _b in pts) / len(pts)
    k = _M_PER_DEG * math.cos(math.radians(lat0))
    hull = MultiPoint([((b - pts[0][1]) * k, (a - pts[0][0]) * _M_PER_DEG)
                       for a, b in pts]).convex_hull
    if hull.geom_type != "Polygon":
        return False
    from ..geom.rotated_rect import rotated_rectangle
    rect = rotated_rectangle(hull)
    if rect.geom_type != "Polygon":
        return False
    c = list(rect.exterior.coords)
    sides = sorted(math.dist(c[i], c[i + 1]) for i in range(2))
    return sides[0] * sides[1] >= law.building_area_m2 and sides[0] >= law.building_side_m


def _over_refused(w: _Witness, law: TerrainLaw, counts: "dict | None",
                  walled: _t.Sequence[_t.Any] = ()) -> bool:
    """Witness (3): a base whose rigid row clears our ground is COUNTED and,
    with ``[placement] terrain_base_over_ground`` off, refused — unless it
    clears it by no more than ``terrain_base_within_m`` (14c (1)) or it is a
    BUILDING (witness 5, #2077 rule C: at any margin)."""
    if not w.over_ground(law):
        return False
    if w.margin <= law.within_m:
        _count(counts, "terrain_carried_within_ground")
        return False
    if _is_building(walled, law):
        _count(counts, "terrain_carried_building_over_ground")
        return False
    _count(counts, "terrain_carried_over_ground" if law.over_ground
           else "terrain_carried_refused_over_ground")
    return not law.over_ground


def _below(parts: _t.Iterable[_t.Any], b: float, law: TerrainLaw) -> bool:
    """Does any of ``parts`` stand on the ground (a foot) or reach more
    than ``split_tol_m`` under the base plane ``b`` (a static aircraft's
    wheels 0.3-0.5 m under its fuselage)?"""
    return any(getattr(p, "feet", ()) or float(p.base_y) < b - law.split_tol_m
               for p in parts)


def _frame_of(anchor: _t.Sequence[float], lift: float) -> tuple:
    return (tuple(round(float(q), 9) for q in anchor), float(lift or 0.0))


def _count(counts: "dict | None", key: str) -> None:
    if counts is not None:
        counts[key] = counts.get(key, 0) + 1
