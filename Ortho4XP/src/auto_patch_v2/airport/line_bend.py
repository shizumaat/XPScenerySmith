"""A FENCE OR A HEDGE FOLLOWS THE GROUND ALONG ITS FOOT (owner RULINGS
2026-12-01g, #2266; extends 2026-11-14a (2)).

Owner, 2026-12-01T22:55Z: "fix hedges and fences. They should not count as
linking buildings together, and fences at least can be skewed vertically to
follow the new terrain."

A seat is one zero per body, and a fence of a MIXED file (``Part.line`` is
a whole file's verdict) is one component of a building's body: MMUN's 340 m
street fence stood at the terminal's 4.30 from 1.5 m over its ground at one
end to 0.9 m under it at the other.  :func:`bend_lines` runs ONCE over the
FINAL bodies (after the touch pass and the deck warp, before the split bar)
and lifts each vertex of such a component by the ground under it: ``D =
ground - (the body's zero + the component's authored foot)``, one value per
plan COLUMN, so the plan position and the height over the foot are kept and
the top follows the foot (``obj8_warp``'s ``verts`` item).

WHICH COMPONENT (all of them; anything else keeps its seat):

* it STANDS on its frame's ground on its own feet (``free_line``: a railing
  on a deck, a parapet, a trench wall, what a building carries never bends);
* it is LINE-SHAPED (``line_object``, 10bb) and a SHEET (:func:`is_sheet`),
  or, in a LINE FILE (``Part.line``), no wider than ``open_frame_seat.
  TOUCH_M``: a file whose every component is line-shaped is its own witness,
  but one component of a mixed file may be a long thin building;
* it stands FREE (``free_line``): at most half of its columns come within
  ``open_frame_seat.TOUCH_M`` of what a building's wall has beside it;
* its authored foot is LEVEL within ``[placement] split_tol_m``, or it is a
  GROUND RIBBON (``line_object.ground_ribbon``: every column carries its
  own foot), whose each column is its own foot;
* somewhere along its foot it is off the ground by more than ``[placement]
  split_tol_m`` (the seat's own foot bar): a line the seat already stands
  within it stays as it is.

THE FIELD.  A panel longer than ``placement_cut.GROUND_CELL_M`` is read that
often between its two columns and cut there (``obj8_warp``'s ``joins``)
wherever the straight foot would leave the ground by more than ``[placement]
authored_keep_tol_m``.  A cut belongs to the column pair, so every triangle
on that edge takes it and nothing tears.

THE LIMITS.  Between two joined foot columns the bend is no steeper than
``[design] bank_slope`` (the ground ribbon's own limit: a fence crossing a
retaining wall is not torn down its face); a component that reads no ground
at a column, or that the bend would not bring nearer its ground, keeps its
seat.  A PIECE no longer than one ground cell whose foot is not level, or
that stands across such a step, is set down rigid on its own feet instead.  A
body
that is a basin, a deck, a deck-plate band, tilted, warped or animated keeps
its seat.  Every refusal is counted.

A seat moves nothing here: the body, its group and its riders keep their
zero.  Nothing here names an airport, a pack or a resource.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import typing as _t

import numpy as np

from . import free_line as _fl
from . import line_object as _lo
from . import obj8_memo as _memo
from .free_line import FreeLaw
from .line_object import columns_of, ground_ribbon

__all__ = ["BendLaw", "FreeLaw", "bend_lines", "SHEET_PLAN_SHARE"]

#: body classes another law seats
_SEATED_CLASSES = ("basin", "deck", "plate_only")
#: a component is a SHEET when its plan-projected area is at most this share
#: of its area (``unit_fence``'s reading of one triangle, of the component)
SHEET_PLAN_SHARE = 0.05


@_dc.dataclass(frozen=True)
class BendLaw:
    """The numbers the pass reads, each where it lives (module doc)."""

    #: what a line is and which stands free (``free_line``)
    free: FreeLaw
    #: ``[placement] split_tol_m``
    tol_m: float
    #: ``[placement] authored_keep_tol_m``
    keep_tol_m: float
    #: ``[basin] contact_band_m``
    foot_band_m: float

    @property
    def armed(self) -> bool:
        return (self.free.line.line_object_ratio > 0.0 and self.free.line.ribbon is not None
                and self.free.elevated_base_m > 0.0 and self.free.walled_m > 0.0
                and self.tol_m > 0.0)


def is_sheet(geom: _t.Any, comp: _t.Any) -> bool:
    """Is the component a standing SHEET (a fence, a hedge panel): its plan-
    projected area at most :data:`SHEET_PLAN_SHARE` of its area.  A building
    that is one long component carries its roof."""
    t = np.asarray(comp.tris)
    v = geom.vertices
    n = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
    full = float(np.linalg.norm(n, axis=1).sum())
    return full > 0.0 and float(np.abs(n[:, 1]).sum()) <= SHEET_PLAN_SHARE * full


class _Columns:
    """One component's plan COLUMNS (``line_object.columns_of``): ``idx`` its
    vertices, ``col`` the column of each, ``xz`` and ``lo`` per column, which
    are FEET, and the JOINS: the column pairs a triangle spans."""

    def __init__(self, geom: _t.Any, comp: _t.Any, law: BendLaw) -> None:
        t = np.asarray(comp.tris)
        self.idx, self.col, self.xz, self.lo, _hi = columns_of(geom.vertices, t)
        ribbon = ground_ribbon(geom.vertices, t, law.free.line.ribbon,
                                   law.free.line.line_object_max_h) is not None
        at = np.zeros(int(self.idx.max()) + 1, dtype=np.int64)
        at[self.idx] = self.col
        c = np.sort(at[t], axis=1)
        e = np.vstack([c[:, [0, 1]], c[:, [1, 2]], c[:, [0, 2]]])
        e = np.unique(e[e[:, 0] != e[:, 1]], axis=0)
        self.joins = e.reshape(-1, 2)
        #: a FOOT: in the foot band, and no joined column lies under it more
        #: steeply than the ground ribbon's limit (a leaning sheet's head)
        self.feet = self.lo <= float(self.lo.min()) + law.foot_band_m
        for i, j in ((0, 1), (1, 0)):
            a, b = self.joins[:, i], self.joins[:, j]
            run = np.hypot(*(self.xz[a] - self.xz[b]).T)
            self.feet[a[self.lo[a] - self.lo[b] > law.free.line.ribbon.slope_max * run]] = False
        med = float(np.median(self.lo[self.feet]))
        #: the authored foot each column's height is kept over, ``None``
        #: where no one foot line can be read (neither level nor a ribbon)
        self.ref: "np.ndarray | None" = None
        if float(np.abs(self.lo[self.feet] - med).max()) <= law.tol_m:
            self.ref = np.full(len(self.lo), med)
        elif ribbon:
            self.ref = self.lo.copy()

    def lifted(self, d: np.ndarray) -> tuple:
        """:attr:`Bend.verts` under the columns' lifts ``d``."""
        return tuple((int(v), int(k), round(float(d[k]), 4))
                     for v, k in zip(self.idx, self.col, strict=True))


def _ground(surface: _t.Callable, ll: _t.Sequence[tuple]) -> np.ndarray:
    """The surface under each point, NaN where none reads."""
    many = getattr(surface, "many", None)
    z = (many([p[0] for p in ll], [p[1] for p in ll]) if many is not None
         else [surface(p[0], p[1]) for p in ll])
    return np.asarray([math.nan if q is None else float(q) for q in z], float)


def _keep(s: np.ndarray, d: np.ndarray, tol: float) -> list[int]:
    """The inner stations of ``d`` over ``s`` a straight line between its
    kept neighbours misses by more than ``tol``; NaN stations are never
    kept (Douglas-Peucker, the worst first)."""
    out: list[int] = []
    todo = [(0, len(s) - 1)]
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        off = np.abs(d[a + 1:b] - np.interp(s[a + 1:b], [s[a], s[b]], [d[a], d[b]]))
        off = np.where(np.isnan(off), -1.0, off)
        k = int(off.argmax())
        if off[k] > tol:
            k += a + 1
            out.append(k)
            todo += [(a, k), (k, b)]
    return sorted(out)


@_dc.dataclass(frozen=True)
class Bend:
    """What :func:`bend_of` answers for one component."""

    why: str                                          # "bent", else the refusal
    #: ``(authored vertex, its column, D)``
    verts: tuple[tuple[int, int, float], ...] = ()
    #: ``(column, column, ((share from the first, D), ...))``: a cut panel
    joins: tuple = ()
    #: the foot's distance from its ground along the foot: |worst|, |median|
    before: tuple[float, float] = (0.0, 0.0)
    after: tuple[float, float] = (0.0, 0.0)
    grade: float = 0.0
    feet: int = 0


def bend_of(geom: _t.Any, comp: _t.Any, zero: float, surface: _t.Callable,
            to_ll: _t.Callable[[float, float], tuple[float, float]], law: BendLaw,
            step_m: float) -> Bend:
    """The bend of one component whose authored ``y = 0`` the body's seat
    puts at ``zero``: the module doc's FIELD and LIMITS, read on
    ``surface``."""
    c = _Columns(geom, comp, law)
    g = _ground(surface, [to_ll(float(x), float(z)) for x, z in c.xz])
    if np.isnan(g).any():
        return Bend("off_surface")
    foot = np.nonzero(c.feet)[0]
    piece = float(np.hypot(*np.ptp(c.xz, axis=0))) <= step_m
    if c.ref is None:
        return _set_down(c, zero, g, foot, law) if piece else Bend("foot_not_level")
    d = g - (zero + c.ref)
    err0, err1 = [zero + c.lo[foot] - g[foot]], [c.lo[foot] - c.ref[foot]]
    grade, joins = 0.0, []
    for i, j in c.joins.tolist():
        run = math.dist(c.xz[i], c.xz[j])
        n = int(run // step_m)
        s = np.linspace(0.0, 1.0, n + 2)
        gs = np.concatenate([[g[i]], _ground(surface, [
            to_ll(*(c.xz[i] + q * (c.xz[j] - c.xz[i])).tolist()) for q in s[1:-1]]) if n
            else [], [g[j]]])
        ds = gs - (zero + np.interp(s, [0.0, 1.0], c.ref[[i, j]]))
        at = _keep(s, ds, law.keep_tol_m)
        k = [0, *at, n + 1]
        grade = max(grade, float(np.max(np.abs(np.diff(ds[k])) / (np.diff(s[k]) * run))))
        if at:
            joins.append((i, j, tuple((round(float(s[q]), 6), round(float(ds[q]), 4))
                                      for q in at)))
        if n and c.feet[i] and c.feet[j]:
            lo = np.interp(s, [0.0, 1.0], c.lo[[i, j]])
            err0.append(zero + lo - gs)
            err1.append(zero + lo + np.interp(s, s[k], ds[k]) - gs)
    e0, e1 = (np.abs(np.concatenate(e)) for e in (err0, err1))
    e0, e1 = e0[~np.isnan(e0)], e1[~np.isnan(e1)]
    out = Bend("bent", (), (), (float(e0.max()), float(np.median(e0))),
               (float(e1.max()), float(np.median(e1))), grade, len(foot))
    if out.before[0] <= law.tol_m:
        return _dc.replace(out, why="on_ground")
    if grade > law.free.line.ribbon.slope_max:
        return _set_down(c, zero, g, foot, law) if piece else _dc.replace(out, why="steep")
    if out.after[0] >= out.before[0]:
        return _dc.replace(out, why="no_better")
    return _dc.replace(out, joins=tuple(joins), verts=c.lifted(d))


def _set_down(c: _Columns, zero: float, g: np.ndarray, foot: np.ndarray,
              law: BendLaw) -> Bend:
    """A PIECE (no longer than one ground cell) no bend can carry, set down
    rigid on the median of its own feet's ground."""
    e = zero + c.lo[foot] - g[foot]
    d = -float(np.median(e))
    b0, b1 = np.abs(e), np.abs(e + d)
    out = Bend("set_down", (), (), (float(b0.max()), float(np.median(b0))),
               (float(b1.max()), float(np.median(b1))), 0.0, len(foot))
    if out.before[0] <= law.tol_m:
        return _dc.replace(out, why="on_ground")
    if out.after[0] >= out.before[0]:
        return _dc.replace(out, why="no_better")
    return _dc.replace(out, verts=c.lifted(np.full(len(c.lo), d)))


def _off_ground(geom: _t.Any, ps: _t.Sequence[tuple], zeros: _t.Sequence[float],
                surface: _t.Callable, to_ll: _t.Callable, law: BendLaw,
                step_m: float) -> list[bool]:
    """Which components may be off the ground by more than the bar: one
    batched read of their foot-band vertices.  A component longer than one
    ground cell is always read in full (a long panel misses the ground
    between its columns)."""
    if not ps:
        return []
    v = geom.vertices
    vs = [np.unique(np.asarray(comp.tris).reshape(-1)) for _p, comp in ps]
    i, k = np.concatenate(vs), np.repeat(np.arange(len(ps)), [len(q) for q in vs])
    floor = np.asarray([float(comp.min_y) for _p, comp in ps])
    span = np.asarray([float(np.hypot(*np.ptp(v[q][:, [0, 2]], axis=0))) for q in vs])
    # a column's lowest vertex, near its component's lowest
    order = np.lexsort((v[i, 1], np.round(v[i, 2], 2), np.round(v[i, 0], 2), k))
    i, k = i[order], k[order]
    x, z = np.round(v[i, 0], 2), np.round(v[i, 2], 2)
    low = np.r_[True, (np.diff(k) != 0) | (np.diff(x) != 0) | (np.diff(z) != 0)]
    low &= v[i, 1] <= floor[k] + law.tol_m
    i, k = i[low], k[low]
    g = _ground(surface, [to_ll(float(a), float(b)) for a, b in v[i][:, [0, 2]]])
    off = np.abs(np.asarray(zeros)[k] + v[i, 1] - g)
    hit = span > step_m
    hit[k[np.isnan(off) | (off > law.tol_m)]] = True
    return hit.tolist()


def _candidates(plan: _t.Any, law: BendLaw) -> dict[str, list]:
    """``member id -> [(part, component)]``: the plan's line components that
    stand on the ground on their own feet (module doc)."""
    from .open_frame_seat import TOUCH_M
    from .placement_cut import pristine_path
    out: dict[str, list] = {}
    for u in plan.units:
        for m in u.members:
            ps = [p for p in m.parts if law.free.stands(p)
                  and (p.line or p.height_m < law.free.line.line_object_max_h)]
            if not ps:
                continue
            try:
                geom = _memo.parse(pristine_path(m))
            except (OSError, ValueError):
                continue
            comps = _memo.components(geom)
            got = [(p, comps[p.comp]) for p in ps if 0 <= p.comp < len(comps)
                   and _lo.is_line_shaped(geom, comps[p.comp], law.free.line)
                   and (is_sheet(geom, comps[p.comp]) or (
                       p.line and _lo.component_shape(geom, comps[p.comp])[1] <= TOUCH_M))]
            if got:
                out[m.id] = got
    return out


def _refused(b: _t.Any) -> str:
    """Why a body's lines keep its seat, or ``""``."""
    if b.body_class in _SEATED_CLASSES or b.band is not None:
        return "seated_class"
    if getattr(b.seat, "applied", False):
        return "seat_tilt"
    if b.warp:
        return "warped"
    if b.anchor.surface_z is None or b.msl_z is not None:
        return "off_surface"
    return ""


def _owned(bodies: _t.Sequence[_t.Any], ps: _t.Sequence[tuple]) -> list[tuple]:
    """``(body index, part, component)`` of every candidate each body
    writes: whole, or (a body cut by triangle) some of its triangles."""
    whole: dict[int, list[int]] = {}
    for j, b in enumerate(bodies):
        for c in b.cut_components:
            whole.setdefault(int(c), []).append(j)
    by_tri = [(j, set(b.components), {int(i) for t in b.tris for i in t})
              for j, b in enumerate(bodies) if b.tris]
    out = []
    for p, comp in ps:
        js = list(whole.get(p.comp, ()))
        if by_tri:
            vs = set(np.unique(np.asarray(comp.tris)).tolist())
            js += [j for j, cs, cut in by_tri
                   if j not in js and p.comp in cs and cut & vs]
        out.extend((j, p, comp) for j in js)
    return out


def _row(m: _t.Any, p: _t.Any, b: _t.Any, q: Bend) -> dict:
    """One component's row of the pass's table."""
    return {"member": m.id, "resource": m.resource, "comp": p.comp, "body": b.body_id,
            "line_file": bool(p.line), "lat": round(p.lat, 6), "lon": round(p.lon, 6),
            "why": q.why, "feet": q.feet, "before": [round(x, 3) for x in q.before],
            "after": [round(x, 3) for x in q.after], "grade": round(q.grade, 4),
            "cut_panels": len(q.joins)}


@_dc.dataclass(frozen=True)
class _Ctx:
    """What one :func:`bend_lines` pass shares between its records."""

    surface: _t.Callable
    law: BendLaw
    counts: dict
    table: list
    solids: _t.Any
    xy: _t.Callable


def _bend_record(rec: _t.Any, u: _t.Any, m: _t.Any, ps: _t.Sequence[tuple],
                 ctx: _Ctx) -> "tuple | None":
    """The record's bodies with their lines bent (module doc), ``None`` where
    none bends; one table row per component off the ground."""
    from functools import partial

    from .deck_profile import _has_anim
    from .open_frame_seat import TOUCH_M
    from .placement_cut import GROUND_CELL_M, authored_latlon, pristine_path
    from .placement_file import named_body
    law, surface = ctx.law, ctx.surface
    geom = _memo.parse(pristine_path(m))
    to_ll = partial(_ll, authored_latlon, float(u.anchor[0]), float(u.anchor[1]),
                    float(m.heading_deg))
    bs, owned = list(rec.bodies), _owned(rec.bodies, ps)
    zeros = [0.0 if _refused(bs[j]) else float(bs[j].anchor.surface_z)
             - float(bs[j].anchor.y_zero) + float(bs[j].lift_m or 0.0) - float(m.zero_y)
             for j, _p, _c in owned]
    off = _off_ground(geom, [(p, c) for _j, p, c in owned], zeros, surface, to_ll, law,
                      GROUND_CELL_M)
    got: dict[int, list[Bend]] = {}
    for (j, p, comp), zero, is_off in zip(owned, zeros, off, strict=True):
        why = _refused(bs[j]) or ("anim" if is_off and _has_anim(m) else "")
        q = (Bend(why) if why else Bend("on_ground") if not is_off else
             bend_of(geom, comp, zero, surface, to_ll, law, GROUND_CELL_M))
        if q.verts:
            pts = np.unique(np.round(geom.vertices[[v for v, _k, _d in q.verts]][:, [0, 2]], 2),
                            axis=0)
            if not ctx.solids.free(np.asarray([ctx.xy(*to_ll(float(x), float(z)))
                                               for x, z in pts]), TOUCH_M):
                q = _dc.replace(q, why="beside_a_body", verts=(), joins=())
        ctx.counts[f"line_bend_{q.why}"] = ctx.counts.get(f"line_bend_{q.why}", 0) + 1
        if is_off:
            ctx.table.append(_row(m, p, bs[j], q))
        if q.verts:
            got.setdefault(j, []).append(q)
    for j, qs in got.items():
        bs[j] = named_body(m, bs[j], warp=tuple(("line", q.verts, q.joins) for q in qs))
    return tuple(bs) if got else None


def _ll(latlon: _t.Callable, la0: float, lo0: float, heading: float, x: float,
        z: float) -> tuple[float, float]:
    return latlon(x, z, la0, lo0, heading)


def bend_lines(splits: _t.Sequence[_t.Any], plan: _t.Any, counts: dict, *, law: BendLaw,
               surface: _t.Callable, cut_log: "_t.Mapping[int, tuple] | None" = None,
               write: bool = False) -> tuple[list, list]:
    """``(splits, table)``: every standing line component that is off the
    ground bent onto it (module doc); one table row per component read."""
    from .touch_graph import local_metres
    from .touch_seat import _recut, _renamed_riders
    splits, before = list(splits), list(splits)
    members = {m.id: (u, m) for u in plan.units for m in u.members}
    cand = _candidates(plan, law) if law.armed else {}
    table: list = []
    if not cand or not splits:
        return splits, table
    a0 = next(b.anchor for r in splits for b in r.bodies)
    xy = local_metres(float(a0.lat), float(a0.lon))
    lines = {p.pid for ps in cand.values() for p, _c in ps}
    solids = _fl.Solids([g for u in plan.units for m in u.members for p in m.parts
                         if p.pid not in lines and law.free.solid(p)
                         for g in _fl.polygons(p, xy)])
    changed: set[int] = set()
    for ri, rec in enumerate(splits):
        ps = cand.get(rec.placement_id)
        if ps and rec.placement_id in members:
            bs = _bend_record(rec, *members[rec.placement_id], ps,
                              _Ctx(surface, law, counts, table, solids, xy))
            if bs is not None:
                splits[ri] = _dc.replace(rec, bodies=bs)
                changed.add(ri)
    if changed:
        frames = [str(members[r.placement_id][0].id) if r.placement_id in members else ""
                  for r in splits]
        names = _recut(splits, frames, before, changed, cut_log or {}, write, counts)
        _renamed_riders(splits, frames, names)
    return splits, table
