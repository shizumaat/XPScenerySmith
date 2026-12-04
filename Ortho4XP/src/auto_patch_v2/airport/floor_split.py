"""§16g (10) (1) A CLUSTER IS ONE BUILDING, inside a footprint-view group
(#2383 R3; the 607 ``_floor_split``, 7dca446f5, under 12-02a).

The pad cluster is one view group (``placement_family.plan_clusters``),
but the pad consumers still assume ONE ground floor per cluster
(``constraints/cluster_pad``, ``classify/pad_sunk``): a group whose
touching footed bodies stand on floors more than ``floor_split_m`` apart
(KMCI: the new terminal and its garage) is parted there, as the touch
chain did before stage 4.  An ELEVATED body (no ground-contact
component, 14z) splits nothing -- it joins by touch alone, or a tall
building would split per storey.  The object stage's groups are not
this and are unchanged.
"""
from __future__ import annotations

import typing as _t

from ..geom.union_find import find_root
from .placement_contact import m_per_deg_exact, ring_metres
from .ring_contact_batch import polys_touch_many

__all__ = ["split_floors"]


def _parts(grp: _t.Sequence[int], shims: _t.Sequence[_t.Any]) -> dict[int, int]:
    return {p: i for i in grp for p in shims[i].pids}


def _box_pairs(grp: _t.Sequence[int], shims: _t.Sequence[_t.Any],
               touch_m: float) -> set[tuple[int, int]]:
    """Body pairs of ``grp`` whose part boxes come within ``touch_m``."""
    import numpy as np
    import shapely
    own = [(i, b) for i in grp for b in shims[i].part_boxes]
    b = np.asarray([q for _i, q in own], dtype=float).reshape(-1, 4)
    dla = touch_m / 111_132.0
    dlo = dla / np.maximum(np.cos(np.radians(b[:, 0])), 1e-6)
    grown = shapely.box(b[:, 1] - dlo, b[:, 0] - dla, b[:, 3] + dlo, b[:, 2] + dla)
    x, y = shapely.STRtree(grown).query(grown, predicate="intersects")
    return {(min(own[s][0], own[t][0]), max(own[s][0], own[t][0]))
            for s, t in zip(x.tolist(), y.tolist()) if own[s][0] != own[t][0]}


def _joins(a: _t.Any, b: _t.Any, floor_split_m: float) -> bool:
    """14z: only two FOOTED bodies' ground floors may part them."""
    return (not (a.footed and b.footed)
            or abs(float(a.floor) - float(b.floor)) <= floor_split_m)


def split_floors(groups: _t.Mapping[_t.Any, list[int]], shims: _t.Sequence[_t.Any],
                 contacts: _t.Iterable[tuple[int, int]], touch_m: float,
                 floor_split_m: float, counts: "dict | None" = None
                 ) -> dict[_t.Any, list[int]]:
    """``groups`` (cluster key -> its bodies' indices into ``shims``) with
    every group of two or more bodies split where two TOUCHING footed
    bodies' ground floors differ by more than ``floor_split_m``.  Touch is
    the plan's ``contacts`` (part pairs: a spanning subset of the view's
    links) and every pair of part boxes within ``touch_m``, confirmed on
    the bodies' footprint rings.  The piece holding the group's first body
    keeps its key; another is keyed ``("p", its least part id)``.  0
    disarms."""
    if floor_split_m <= 0.0:
        return dict(groups)
    links = tuple(contacts)
    out: dict[_t.Any, list[int]] = {}
    n_split = 0
    for key, grp in groups.items():
        if len(grp) < 2 or not any(shims[i].footed for i in grp):
            out[key] = grp
            continue
        at = _parts(grp, shims)
        par = {i: i for i in grp}

        def _join(a: int, b: int) -> None:
            par[find_root(par, a)] = find_root(par, b)
        for p, q in links:
            a, b = at.get(p), at.get(q)
            if a is not None and b is not None and a != b and _joins(
                    shims[a], shims[b], floor_split_m):
                _join(a, b)
        todo = [(a, b) for a, b in sorted(_box_pairs(grp, shims, touch_m))
                if find_root(par, a) != find_root(par, b)
                and _joins(shims[a], shims[b], floor_split_m)]
        if todo:
            b0 = shims[grp[0]].part_boxes[0]
            ml, mo = m_per_deg_exact(0.5 * (float(b0[0]) + float(b0[2])))
            rings = {i: [ring_metres(r, ml, mo) for r in shims[i].rings]
                     for pr in todo for i in pr}
            idx = sorted(rings)
            pos = {i: k for k, i in enumerate(idx)}
            hit = polys_touch_many([rings[i] for i in idx],
                                   [(pos[a], pos[b]) for a, b in todo], touch_m)
            for (a, b), t in zip(todo, hit.tolist()):
                if t:
                    _join(a, b)
        comp: dict[int, list[int]] = {}
        for i in grp:
            comp.setdefault(find_root(par, i), []).append(i)
        first = find_root(par, grp[0])
        for r, piece in comp.items():
            out[key if r == first else ("p", min(min(shims[i].pids) for i in piece))] = piece
        n_split += len(comp) - 1
    if counts is not None and n_split:
        counts["cluster_floor_splits"] = n_split
    return out
