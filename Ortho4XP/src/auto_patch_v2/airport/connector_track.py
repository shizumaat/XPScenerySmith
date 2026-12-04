"""THE LONG THIN CONNECTOR (owner RULINGS 2026-12-04c, its criteria
2026-12-04g): a rail track or an elevated line on its supports never joins
the buildings it links into one rigid group when the slope needs the cut.

THE CLASS FROM THE OBJECT ITSELF (12-04g, :func:`long_thin`, read in
``footprint_connector.solid_connectors`` through :func:`judge`): a
topology connector is LONG THIN when (1) it is at least ``[placement]
connector_thin_ratio`` times as long as it is wide and ONE run along its
length (no stretch of its axis ``connector_span_m`` long -- the open-ground
reach -- without a part of it: two pieces that far apart are two objects),
(2) its two ends enter two different units, (3) it is carried on repeated
discrete supports -- a plate-only run over ``connector_solid_gap_m`` (S1
fails: no continuous wall) and three or more separate supports along it,
at least one of them standing on its ground (``[rebake] elevated_base_m``;
12-04c "its piers touch the sloping ground": a run of elements hung inside
a building or on its upper floors is carried by the building, not by
piers) -- and (4) it is not
enclosed (no floor with a roof a storey over it: an enclosed skybridge
stays rigid, 17t (2)).  (5) THE SLOPE NEEDS IT (12-04c: "its piers touch
the sloping ground"): it is CUT when, held rigid, it would leave a support
or an end off the ground by more than the visual ground bar ``visual_m``
-- the larger of the ground's spread under its supports and its two ends,
and the difference between its two end clusters' own seats (the median
ground over each end component's boxes), both read on the airport DEM
(:func:`_rigid_drop_m`); otherwise it is SOLID, rigid in its group,
whatever S1 says.  ONLY a long thin connector parts its group (owner
RULINGS 2026-12-04h): any other topology connector is SOLID whatever §2's
S1/S3/S4 say -- their cuts stop cutting.

A cut long thin connector parts out WITH ITS SUPPORTS (:func:`track_parts`,
12-04c (1)): every other stretch of its member, each still the body the
footprint view made of it.
"""
from __future__ import annotations

import collections as _cl
import dataclasses as _dc
import typing as _t

from .footprint_connector import connector_verdict, plan_shape, tall_runs

__all__ = ["LongThinLaw", "long_thin", "judge", "track_parts", "track_cut"]

#: 12-04g (3) "repeated" supports: more than the two a span needs at its ends.
SUPPORTS_MIN = 3


@_dc.dataclass(frozen=True)
class LongThinLaw:
    """The numbers 12-04g (1)-(4) read, each where it lives (module doc)."""

    thin_ratio: float
    chain_min_height_m: float
    gap_max_m: float
    span_m: float = 0.0
    stand_m: float = float("inf")


def long_thin(cn: _t.Any, parts: _t.Sequence[_t.Any], law: LongThinLaw) -> bool:
    """12-04g (1)-(4) for the topology connector ``cn`` (its non-line
    ``parts``); (5) is the verdict's (:func:`judge`)."""
    if law.thin_ratio <= 0.0 or not cn.end_a or not cn.end_b or cn.end_a == cn.end_b:
        return False                                            # (2)
    runs, length, along_lat = tall_runs(parts, law.chain_min_height_m)
    if length <= 0.0 or _supports(runs, law.gap_max_m) < SUPPORTS_MIN:
        return False                                            # (3)
    if not any(float(getattr(p, "base_y", 0.0)) <= law.stand_m
               and float(getattr(p, "height_m", 0.0)) >= law.chain_min_height_m
               for p in parts):
        return False                                            # (3) no pier on the ground
    if length < law.thin_ratio * _width_m(parts, length, along_lat):
        return False                                            # (1)
    if law.span_m > 0.0 and _axis_gap_m(parts, along_lat) >= law.span_m:
        return False                                            # (1) not one run
    return not _enclosed(parts, law.chain_min_height_m)         # (4)


def _supports(runs: _t.Sequence[tuple[float, float]], gap_max_m: float) -> int:
    """12-04g (3): how many separate supports stand along the axis, or 0
    where some stretch is no plate-only run over ``gap_max_m`` apart from
    the next (a continuous wall is no row of piers)."""
    n, cur, open_run = 0, None, False
    for lo, hi in runs:
        if cur is None or lo > cur:
            n += 1
            open_run |= cur is not None and lo - cur > gap_max_m
            cur = hi
        else:
            cur = max(cur, hi)
    return n if open_run or gap_max_m <= 0.0 else 0


def _axis_gap_m(parts: _t.Sequence[_t.Any], along_lat: bool) -> float:
    """12-04g (1) "one run": the longest stretch of the long axis (m) no
    part of the body covers."""
    from .placement_contact import m_per_deg_exact
    k = 0 if along_lat else 1
    ml, mo = m_per_deg_exact(float(parts[0].box[0]))
    scale = ml if along_lat else mo
    spans = sorted((float(p.box[k]), float(p.box[k + 2])) for p in parts)
    gap, reach = 0.0, spans[0][1]
    for lo, hi in spans[1:]:
        gap = max(gap, lo - reach)
        reach = max(reach, hi)
    return gap * scale


def _width_m(parts: _t.Sequence[_t.Any], length_m: float, along_lat: bool) -> float:
    """12-04g (1): the body's width -- its plan area per metre of its long
    axis, or the median extent of its parts ACROSS that axis where that is
    more (a row of wide piers is as wide as its piers, however far apart)."""
    from .placement_contact import m_per_deg_exact
    shape = plan_shape(parts)
    if shape is None or length_m <= 0.0:
        return 0.0
    ml, mo = m_per_deg_exact(float(shape.centroid.x))
    across = sorted(((p.box[3] - p.box[1]) * mo if along_lat else (p.box[2] - p.box[0]) * ml)
                    for p in parts)
    return max(float(shape.area) * ml * mo / length_m, float(across[len(across) // 2]))


def _enclosed(parts: _t.Sequence[_t.Any], storey_m: float) -> bool:
    """12-04g (4): a floor with a roof over it -- two plates of the body a
    storey (``storey_m``) or more apart, the higher covering more than half
    of the lower's plan box."""
    flat = [p for p in parts if not p.line and float(getattr(p, "height_m", 0.0)) < storey_m]
    if len(flat) < 2:
        return False
    import shapely
    corners = [(p.box[1], p.box[0], p.box[3], p.box[2]) for p in flat]
    boxes = shapely.box(*zip(*corners, strict=True))
    i, j = shapely.STRtree(boxes).query(boxes, predicate="intersects")
    area = shapely.area(boxes)
    for a, b in zip(i.tolist(), j.tolist(), strict=True):
        lo, hi = flat[a], flat[b]
        if float(hi.base_y) - float(lo.base_y) < storey_m or area[a] <= 0.0:
            continue
        if 2.0 * float(shapely.area(shapely.intersection(boxes[a], boxes[b]))) > area[a]:
            return True
    return False


def _rigid_drop_m(cn: _t.Any, parts: _t.Sequence[_t.Any], ground,
                 chain_min_height_m: float) -> "float | None":
    """12-04g (5): how far the long thin connector ``cn`` (its non-line
    ``parts``), held rigid and level, leaves the ground -- the larger of
    the ``ground(lat, lon)`` spread under its supports (each part
    ``chain_min_height_m`` tall, at its box centre) and its two ends, and
    the difference between the median ground over its two end
    components' boxes (``cn.boxes_a`` / ``boxes_b``: each end cluster's
    own seat).  ``None`` where the ground reads nothing."""
    import numpy as np
    pts = [(0.5 * (p.box[0] + p.box[2]), 0.5 * (p.box[1] + p.box[3])) for p in parts
           if float(getattr(p, "height_m", 0.0)) >= chain_min_height_m]
    _r, _L, along_lat = tall_runs(parts, chain_min_height_m)
    k = 0 if along_lat else 1
    lo = min(p.box[k] for p in parts)
    hi = max(p.box[k + 2] for p in parts)
    mid = 0.5 * (min(p.box[1 - k] for p in parts) + max(p.box[3 - k] for p in parts))
    pts += [(lo, mid), (hi, mid)] if along_lat else [(mid, lo), (mid, hi)]
    z = [v for v in (ground(la, lo_) for la, lo_ in pts) if v is not None]
    drop = max(z) - min(z) if len(z) >= 2 else None

    def seat(boxes) -> "float | None":
        got = [v for b in boxes for v in (ground(0.5 * (b[0] + b[2]), 0.5 * (b[1] + b[3])),)
               if v is not None]
        return float(np.median(got)) if got else None
    sa, sb = seat(getattr(cn, "boxes_a", ())), seat(getattr(cn, "boxes_b", ()))
    if sa is not None and sb is not None:
        drop = max(drop or 0.0, abs(sa - sb))
    return drop


def judge(conns: _t.Iterable[_t.Any], parts: _t.Mapping[int, tuple], ground,
          *, visual_m: float, chain_min_height_m: float,
          gap_max_m: float, step_max_m: float, thin_ratio: float = 0.0,
          span_m: float = 0.0, stand_m: "float | None" = None,
          counts: "dict | None" = None) -> list:
    """The verdicts of the topology connectors in ``conns``; ``parts``:
    part id -> (part, member).  A LONG THIN connector (:func:`long_thin`)
    is CUT when, held rigid, it leaves the ground by more than ``visual_m``
    (:func:`_rigid_drop_m`) and SOLID otherwise (12-04g (5)); any other is
    SOLID (12-04h) where its ends step by ``visual_m``, a member (no
    verdict) where they do not (§16g (6)).  ``stand_m``: the base a
    standing support stays within (``[rebake] elevated_base_m`` unless
    given)."""
    if stand_m is None:
        from .free_line import free_law
        stand_m = free_law().elevated_base_m
    law = LongThinLaw(thin_ratio, chain_min_height_m, gap_max_m, span_m, stand_m)
    tally = _cl.Counter()
    out = []
    for cn in conns:
        ps = [parts[q][0] for q in sorted(cn.pids) if q in parts]
        if not ps:
            continue
        m = parts[next(q for q in sorted(cn.pids) if q in parts)][1]
        step, v = connector_verdict(cn, ps, m, ground,
                                    chain_min_height_m=chain_min_height_m,
                                    gap_max_m=gap_max_m, step_max_m=step_max_m)
        body = [p for p in ps if not p.line]
        if long_thin(cn, body, law):
            drop = _rigid_drop_m(cn, body, ground, chain_min_height_m)
            cut = drop is not None and drop > visual_m
            tally["connectors_long_thin_" + ("cut" if cut else "rigid")] += 1
            out.append(_dc.replace(v, solid=not cut, thin=True))
            continue
        if step is None or step < visual_m:
            tally["connectors_member_no_step"] += 1
            continue
        tally["connectors_rigid_not_long_thin"] += not v.solid
        out.append(_dc.replace(v, solid=True))              # 12-04h
    if counts is not None:
        counts.update(tally)
    return out


def track_parts(plan: _t.Any, verdicts: _t.Iterable[_t.Any],
                groups: _t.Mapping[int, int]) -> "list[frozenset[int]]":
    """12-04c (1) "the connector AND ITS SUPPORTS": what the object stage
    parts out of the footprint view's ``groups``, one entry per new group.
    A cut connector's own parts; for a cut LONG THIN one, also every other
    stretch of its member, each still the body the view made of it (a pier
    alone, the deck plate, the span the view joined to a face plate) --
    never one body of the whole line, which would seat kilometres of track
    rigid."""
    from .footprint_view import FREE
    of: dict[int, _t.Any] = {}
    for u in getattr(plan, "units", ()):
        for m in u.members:
            for p in m.parts:
                of[p.pid] = m
    out: list[frozenset[int]] = []
    for v in verdicts:
        if v.solid:
            continue
        got = [frozenset(v.pids)]
        m = of.get(v.pids[0]) if v.pids else None
        if m is not None and v.thin:
            by: dict[int, set[int]] = {}
            for p in m.parts:
                g = groups.get(p.pid)
                if g not in (None, FREE) and p.pid not in v.pids:
                    by.setdefault(g, set()).add(p.pid)
            got += [frozenset(x) for _g, x in sorted(by.items())]
        out.extend(x for x in got if x and x not in out)
    return out


def track_cut(plan: _t.Any, verdicts: _t.Iterable[_t.Any]) -> frozenset[int]:
    """Every part id :func:`track_parts` parts out over the plan's own
    footprint view -- the cut set the plan-wide unit reading and the pack's
    clusters take, so a track's supports leave every unit they joined
    (§16g (9) one population with the object stage's ``cut_view``)."""
    from .footprint_view import plan_groups
    from .placement_family import _groups_memo
    own = track_parts(plan, verdicts, _groups_memo(plan, plan_groups))
    return frozenset().union(*own) if own else frozenset()

