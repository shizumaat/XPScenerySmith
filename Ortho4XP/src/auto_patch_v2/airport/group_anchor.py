"""ONE DSF POINT PER GROUP (owner RULINGS 2026-12-02a V5; grouping stage 5,
SPEC-stage45 §2).

A footprint-view group stands at ONE zero (stage 4).  Written body by
body, each file is anchored at its own point and drapes on the mesh
there, so the group's one zero is only as rigid as the ground reads
agree, and every later zero move renames the file (its ``y`` is baked)
and cuts it again.  Stage 5 writes the group's bodies at ONE point per
DSF tile, their files keeping the PRISTINE ``y``, their rows carrying the
seat (``OBJECT_AGL``, ``placement_record.Body.row_agl``):

* :func:`elect` -- once per plan, from the plan and the rule zeros only
  (stable across re-seats): per (group, tile) a GROUND-CONTACT foot of
  the group's parts on that tile, drawn (outside every higher pack's
  exclusion box, ``drawn_anchor``'s test), off any walled cut's rise
  (``cut_rise``), where the seat is TRUE -- the surface within
  ``authored_keep_tol_m`` of the foot's height at its share's zero --
  and the ground is FLAT round it (:func:`_flat`), nearest the group's
  footed-area centroid; else a true foot, else a flat one, else the
  nearest foot that reads ground;
* :func:`reanchor` -- inside ``placement_file._cut_and_file``, a WRITTEN
  record's eligible bodies re-anchored at that point: the authored
  ``x, z`` offset re-read there (``placement_file.authored_offset``),
  ``surface_z`` the ground there, ``y_zero = surface_z - zero`` -- every
  reader of ``surface_z - y_zero`` reads the same zero -- and
  ``unbaked_zero_y`` set (the file keeps the pristine ``y``).

KEPT ON THE OLD PATH, byte-identical, and counted
``group_anchor_kept_rows``: a free line or a body of no group, a tilted,
warped, banded or ``msl_z`` body, a datum, plate or isolated seat, a
basin or deck piece, a placement of an excluded anchor, and a body whose
tile has no elected point.  Kept-whole and draped placements never reach
:func:`reanchor`.  Multi-anchor and stock objects are stage 5b.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import typing as _t

from . import anchor_rule as _ar
from .airside_group_seat import TOUCH_M
from .exclusion import excluder_of
from .open_frame_seat import group_key, unit_root
from .placement_motion import ground_contact_feet

__all__ = ["carry_names", "elect", "reanchor"]

#: the body classes another law seats (a pit's ring, a deck on its end
#: lines, a plate): never re-anchored
_OWN_LAW = frozenset({_ar.BASIN, _ar.DECK, _ar.PLATE_ONLY, _ar.LINE_SEGMENT})

#: (group root, (tile lat, tile lon)) -> (lat, lon)
_Points = _t.Mapping[tuple[str, tuple[int, int]], tuple[float, float]]


def _tile(lat: float, lon: float) -> tuple[int, int]:
    return math.floor(lat), math.floor(lon)


def _ground(surface: _t.Any, pts: _t.Sequence[tuple[float, float]]) -> list:
    many = getattr(surface, "many", None)
    if many is not None and pts:
        return list(many([p[0] for p in pts], [p[1] for p in pts]))
    return [surface(la, lo) for la, lo in pts]


def _flat(surface: _t.Any, feet: _t.Sequence[tuple], tol_m: float) -> list[bool]:
    """Per foot: the ground ``TOUCH_M`` (the reach a foot touches at,
    22o) north, south, east and west of it reads within ``tol_m`` of the
    ground at it.  THE ROW DRAPES ON THE DRAWN MESH AT ITS POINT (#2385):
    the whole group hangs off that one height, so the point never sits on
    a riser, where the drawn triangles and the plan's surface part by
    decimetres over centimetres of plan.  MEASURED LDSP (43.53568,
    16.29906): a ``p1#strip`` foot, the drawn mesh 18.67 / 16.70 / 12.96
    across 6 m, the terminal group drawn 0.16 m over its zero."""
    pts: list[tuple[float, float]] = []
    for la, lo, _z in feet:
        ml, mo = _ar._m_per_deg(la)
        d_la, d_lo = TOUCH_M / ml, TOUCH_M / mo
        pts.extend(((la, lo), (la + d_la, lo), (la - d_la, lo), (la, lo + d_lo),
                    (la, lo - d_lo)))
    g = _ground(surface, pts)
    out = []
    for i in range(len(feet)):
        q = g[5 * i:5 * i + 5]
        out.append(None not in q and max(q) - min(q) <= tol_m)
    return out


def _feet_of(plan: _t.Any, groups: _t.Mapping[int, tuple],
             zeros: _t.Mapping[str, tuple[float, float]], band_m: float,
             contact_tol_m: float) -> dict:
    """``(root, tile) -> ([(lat, lon, height at its share's zero)], [(lat,
    lon, area)])``: every group part's ground-contact feet and its plan
    centre weighted by its area."""
    out: dict = {}
    for u in plan.units:
        for m in u.members:
            for p in m.parts:
                seat = groups.get(p.pid)
                if not seat or not seat[0] or not p.feet or getattr(p, "line", False):
                    continue
                r = unit_root(seat[0])
                z = zeros.get(group_key(r, str(u.id)))
                if z is None:
                    continue
                for la, lo, y in ground_contact_feet(p.feet, band_m, contact_tol_m):
                    k = (r, _tile(float(la), float(lo)))
                    feet, cen = out.setdefault(k, ([], []))
                    feet.append((float(la), float(lo), z[0] + z[1] + float(y)))
                k = (r, _tile(float(p.lat), float(p.lon)))
                out.setdefault(k, ([], []))[1].append(
                    (float(p.lat), float(p.lon), max(float(p.area_m2 or 0.0), 1e-6)))
    return out


def elect(plan: _t.Any, groups: _t.Mapping[int, tuple],
          zeros: _t.Mapping[str, tuple[float, float]], surface: _t.Any,
          exclusions: _t.Sequence = (), *, tol_m: float, band_m: float,
          contact_tol_m: float) -> dict:
    """The one DSF point of every (group, tile) (module doc).  ``groups``
    is ``footprint_view.group_seats`` (part id -> (group root, ...)),
    ``zeros`` ``open_frame_seat.root_zeros``' ``group_key -> (zero,
    lift)``."""
    rises = getattr(surface, "rises", None)
    out: dict = {}
    for key, (feet, cen) in sorted(_feet_of(plan, groups, zeros, band_m,
                                            contact_tol_m).items()):
        feet = [f for f in feet if _tile(f[0], f[1]) == key[1]
                and excluder_of(exclusions, f[1], f[0]) is None
                and not (rises is not None and rises.holds(f[0], f[1]))]
        if not feet:
            continue
        g = _ground(surface, [(f[0], f[1]) for f in feet])
        read = [(f, float(q)) for f, q in zip(feet, g, strict=True) if q is not None]
        if not read:
            continue
        w = sum(c[2] for c in cen) or 1.0
        la0 = (sum(c[0] * c[2] for c in cen) / w) if cen else read[0][0][0]
        lo0 = (sum(c[1] * c[2] for c in cen) / w) if cen else read[0][0][1]
        cos = math.cos(math.radians(la0))
        flat = dict(zip((f for f, _q in read), _flat(surface, [f for f, _q in read], tol_m),
                        strict=True))
        true = [f for f, q in read if abs(q - f[2]) <= tol_m]
        pool = ([f for f in true if flat[f]] or true or [f for f, _q in read if flat[f]]
                or [f for f, _q in read])
        best = min(pool, key=lambda f: ((f[0] - la0) ** 2 + ((f[1] - lo0) * cos) ** 2,
                                        f[0], f[1]))
        out[key] = (best[0], best[1])
    return out


def _eligible(b: _t.Any, m: _t.Any) -> bool:
    a = b.anchor
    seat = getattr(b, "seat", None)
    return not (a.surface_z is None or b.body_class in _OWN_LAW or b.msl_z is not None
                or b.warp or b.band is not None or a.datum or a.isolated
                or getattr(m, "plate_kind", "")
                or (seat is not None and getattr(seat, "applied", False)))


def reanchor(record: _t.Any, m: _t.Any, points: _Points,
             root_of: _t.Callable[[_t.Any], "str | None"], surface: _t.Any,
             exclusions: _t.Sequence = (), counts: "dict | None" = None) -> _t.Any:
    """``record`` (a written ``placement_record.Split`` of member ``m``)
    with every eligible group body anchored at its group's point on its
    tile (module doc); unchanged where none is."""
    from .placement_file import authored_offset    # lazy: placement_file asks this
    if excluder_of(exclusions, record.lon, record.lat) is not None:
        return record                  # an excluded placement stays with its row
    out, moved, kept = [], 0, 0
    for b in record.bodies:
        r = root_of(b)
        if r is None:
            out.append(b)
            continue
        a = b.anchor
        pt = points.get((r, _tile(float(a.lat), float(a.lon))))
        sz = surface(*pt) if pt is not None and _eligible(b, m) else None
        if sz is None:
            out.append(b)
            kept += 1
            continue
        zero = float(a.surface_z) - float(a.y_zero)
        y0 = float(sz) - zero
        a2 = _dc.replace(a, lat=pt[0], lon=pt[1], surface_z=float(sz), y_zero=y0,
                         offset=authored_offset(pt[0], pt[1], y0, record.lat,
                                                record.lon, record.heading))
        out.append(_dc.replace(b, anchor=a2,
                               unbaked_zero_y=float(getattr(m, "zero_y", 0.0) or 0.0)))
        moved += 1
    if counts is not None:
        for k, n in (("group_anchor_bodies", moved), ("group_anchor_kept_rows", kept)):
            if n:
                counts[k] = counts.get(k, 0) + n
    return _dc.replace(record, bodies=tuple(out)) if moved else record


def carry_names(before: _t.Any, after: _t.Any, m: _t.Any,
                sets: _t.Iterable[set]) -> None:
    """Each name set of ``sets`` (files a pass holds by name: the Q5
    ``held``, the water ``afloat``) that names a body of ``before`` also
    names it as ``after`` (:func:`reanchor`) will write it -- its riders'
    ``merged_into`` names the written file."""
    if after is before:
        return
    from .placement_file import named_body          # lazy, as reanchor
    sets = tuple(sets)
    for b0, b1 in zip(before.bodies, after.bodies):
        if b1 is b0:
            continue
        old = {str(b0.new_resource), str(named_body(m, b0).new_resource)}
        new = str(named_body(m, b1).new_resource)
        for s in sets:
            if old & s:
                s.add(new)
