"""THE LEVEL SEEDS: OBJECT WITNESSES OF A PASSAGE UNDER A UNIT (round 4;
#1852, #1717; owner RULINGS 2026-11-03b Q340 a, 2026-11-04a (4)/(11); spec
``docs/specs/two-level-regions-20261103.md`` §2.1).

W1, WALLS BELOW THE ZERO (:func:`level_seeds`), read ONCE in
``planar/build``.  A unit's walled parts (``[placement]
chain_min_height_m``) that are no supports (``geom/foot_planes.is_support``)
whose densest ``PLANE_BAND_M`` foot plane stands at least ``[building_pad]
low_level_min_step_m`` under the unit's zero ``z0`` -- its stand-side floor
where the stands read one, else its authored zero -- are a LEVEL SEED: their
rings its footprint, ``z0 - y_feet`` its stated depth.  The at-grade mapped
roads (``road_yield.road_carriageways``) crossing the footprint are its
PASSAGE, and the object's underside over them (``planar/level_underside``)
its roof.  MEASURED KIAH: ``KIAH_Trainstation2.obj``'s walls' feet at y
-3.93 with two service roads and the terminal drive running 76 m through it.

The seeds are read by the structures pass (``planar/viaduct_road``: a
covered road yields to a seed's passage, §19 S1).  The LEVEL under such a
unit is its underside's (owner RULINGS 2026-12-04k, ``planar/low_slices``):
the seeds mint no pad region here any more.

Nothing here names a pack, a resource or an airport.
"""
from __future__ import annotations

import typing as _t

from shapely.geometry import Polygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

from ..geom.valid_area import valid_area
from ..law.tables import role_side
from ..model.map_memo import Same

__all__ = ["level_seeds", "seeds_key"]


class LevelSeed(_t.NamedTuple):
    """One object witness of lower ground: its plan ``footprint`` (frame
    xy), the partition ``unit``, the unit's zero ``z0`` and lower foot plane
    ``y_feet`` (authored y), the stated ``depth`` (``z0 - y_feet``), the
    walled parts read, the at-grade roads' carriageways through it
    (``passage``, or ``None``) and the object's ``underside`` over them
    (``level_underside.underside_over``, or ``None``)."""

    footprint: _t.Any
    unit: int
    z0: float
    y_feet: float
    depth: float
    parts: int
    passage: _t.Any = None
    underside: _t.Any = None
    #: the witness kind (W1 ``"walls"``, the only one built)
    kind: str = "walls"
    #: the carriageway of a covered R6 run under the unit and the run's
    #: kerb zone (``viaduct_road.passage_roads``, §19 S1), or ``None``
    road: _t.Any = None
    kerb_zone: _t.Any = None
    #: the unit's whole plan (every part's rings, frame xy), or ``None``
    plan: _t.Any = None
    #: ``((y, plan), ...)``: the unit's slabs by the plane they stand on
    #: (:func:`_slabs`)
    slabs: tuple = ()


def seeds_key(airport, classification, law) -> tuple:
    """What :func:`level_seeds` reads beyond the pack store's own inputs
    (``planar/pack_reads.held_read``: the DEM, frame, mapped ways, the
    objects, the law), as one key: the airside cells' rings, the
    partition, the boundaries and the apt.dat the stands are read from.
    The late derive's is the main pass's -- no gap piece, pad road or car
    lot is airside -- so its seeds are read once a build (#2206)."""
    cells = tuple(getattr(classification, "cells", None) or ())
    air = tuple((c.ring, c.holes) for c in cells
                if len(c.ring) >= 3 and role_side(law, c.role) == "airside")
    pack = getattr(airport, "pack", None)
    return ("level_seeds", bool(cells), air, Same(getattr(airport, "partition", None)),
            Same(getattr(airport, "boundaries", None)),
            str(getattr(pack, "apt_dat_path", "") or ""), str(getattr(airport, "icao", "") or ""))


def level_seeds(airport, classification, law, cache=None
                ) -> "tuple[tuple[LevelSeed, ...], list[str]]":
    """``(seeds, notes)``: the W1 seeds of the airport (module docstring),
    read off the pack partition, the classification's airside cells and the
    mapped roads (``cache``: the object reads' ``ResourceCache``, for the
    underside) -- before the structures pass (:func:`seeds_key` names every
    input)."""
    part = getattr(airport, "partition", None)
    if part is None or classification is None or not classification.cells:
        return (), []
    from .low_level import _stands_xy
    bp = law.tables.structures.building_pad
    step = float(getattr(bp, "low_level_min_step_m", 0.0) or 0.0)
    if step <= 0.0:
        return (), []
    air = [Polygon(c.ring, c.holes) for c in classification.cells
           if len(c.ring) >= 3 and role_side(law, c.role) == "airside"]
    air = [p if p.is_valid else p.buffer(0.0) for p in air]
    tree = STRtree(air) if air else None
    to_xy = airport.frame.entry()
    stands = _stands_xy(airport, to_xy)
    roads = _carriageways(airport, law)
    seeds: list[LevelSeed] = []
    notes: list[str] = []
    for ui, u in enumerate(part.units):
        parts = [(p, to_xy(p.lon, p.lat)) for m in u.members for p in m.parts
                 if not getattr(p, "line", False)]
        got = _unit_seed(ui, parts, tree, air, stands, law, to_xy, step)
        if got is None:
            continue
        F, z0, y_feet, n = got
        passage = roads(F)
        under = None
        if passage is not None:
            from .level_underside import underside_over
            under = underside_over(u.members, cache, to_xy, passage, y_feet)
        from .low_level import _ring_poly
        plan = valid_area(unary_union([g for p, _xy in parts for rg in p.rings
                                       if (g := _ring_poly(rg, to_xy)) is not None]))
        slabs = _slabs(parts, to_xy, float(law.tables.structures.placement.chain_min_height_m))
        seeds.append(LevelSeed(F, ui, round(z0, 3), round(y_feet, 3), round(z0 - y_feet, 3), n,
                               passage, under, plan=plan, slabs=slabs))
        notes.append(f"unit {ui} depth {z0 - y_feet:.2f} ({n} walled parts, {F.area:.0f} m2"
                     + (f", passage {passage.area:.0f} m2, soffit "
                        f"{(under or {}).get('soffit_y')}" if passage is not None else "")
                     + ")")
    if seeds:
        from .viaduct_road import passage_roads
        kept = passage_roads(airport, law, seeds)
        seeds = [s._replace(road=kept[s.unit][0], kerb_zone=kept[s.unit][1])
                 if s.unit in kept else s for s in seeds]
        notes += [f"unit {u}: a covered road {g.area:.0f} m2 runs in its passage (R6 yields)"
                  for u, (g, _z) in kept.items()]
    return tuple(seeds), notes


def _carriageways(airport, law) -> _t.Callable[[_t.Any], _t.Any]:
    """``F -> `` the at-grade mapped roads' carriageways
    (``road_yield.road_carriageways``) across the footprint ``F``, or
    ``None`` where none crosses it."""
    from .road_yield import road_carriageways
    ways = list(road_carriageways(getattr(airport, "osm_ways", ()) or (), law))
    rtree = STRtree([line for line, _h in ways]) if ways else None

    def through(F):
        if rtree is None:
            return None
        hit = [ways[int(j)] for j in rtree.query(F, predicate="intersects")]
        cuts = [valid_area(line.buffer(h, cap_style="flat").intersection(F)) for line, h in hit]
        cuts = [g for g in cuts if not g.is_empty and g.area > 0.0]
        return valid_area(unary_union(cuts)) if cuts else None
    return through


def _unit_seed(ui, parts, tree, air, stands, law, to_xy, step: float):
    """``(footprint, z0, y_feet, low parts)`` of one unit's walls below its
    zero, or ``None``."""
    from ..airport.airside_group_seat import PLANE_BAND_M
    from ..geom.foot_planes import is_support
    from .low_level import _densest, _ring_poly, stand_floor
    if not parts:
        return None
    wall_min = float(law.tables.structures.placement.chain_min_height_m)
    z0 = 0.0
    if tree is not None and stands:
        xs = [xy[0] for _p, xy in parts]
        ys = [xy[1] for _p, xy in parts]
        hit = tree.query(box(min(xs), min(ys), max(xs), max(ys)).buffer(60.0))
        if len(hit):
            sf = stand_floor(parts, unary_union([air[int(j)] for j in hit]), stands, law, to_xy)
            if sf is not None:
                z0 = float(sf[0])
    low, feet = [], []
    for p, _xy in parts:
        rings = [g for rg in p.rings if (g := _ring_poly(rg, to_xy)) is not None]
        fy = sorted(float(f[2]) for f in (getattr(p, "feet", ()) or ()))
        if (fy and float(getattr(p, "height_m", 0.0) or 0.0) >= wall_min
                and not is_support(p, law) and _densest(fy, PLANE_BAND_M)[1] <= z0 - step):
            low.extend(rings)
            feet.extend(fy)
    if not low:
        return None
    F = valid_area(unary_union(low))
    if F.is_empty:
        return None
    _n, y_feet = _densest(sorted(feet), PLANE_BAND_M)
    return F, z0, float(y_feet), len(low)


def _slabs(parts, to_xy, wall_min: float) -> tuple:
    """``((y, plan), ...)``: the unit's SLABS -- parts lower than a wall
    (``wall_min``): a kerbside, a median, a plate -- grouped by the plane
    they stand on (their densest feet, else their base)."""
    from ..airport.airside_group_seat import PLANE_BAND_M
    from .low_level import _densest, _ring_poly
    by: dict[float, list] = {}
    for p, _xy in parts:
        if float(getattr(p, "height_m", 0.0) or 0.0) >= wall_min:
            continue
        fy = sorted(float(f[2]) for f in (getattr(p, "feet", ()) or ()))
        y = _densest(fy, PLANE_BAND_M)[1] if fy else float(getattr(p, "base_y", 0.0) or 0.0)
        by.setdefault(round(y, 2), []).extend(
            g for rg in p.rings if (g := _ring_poly(rg, to_xy)) is not None)
    return tuple((y, valid_area(unary_union(gs))) for y, gs in sorted(by.items()) if gs)
