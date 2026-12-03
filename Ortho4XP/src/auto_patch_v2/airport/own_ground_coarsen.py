"""§9's COARSENING READ ON THE OWN-GROUND FREE LINES (lane lsplitcap).

A piece nothing carries is written at the ground under its own footprint
(§16 (3), ``placement_file._own_ground_file``).  Pass 3 asks that question
one piece at a time, so a placement of free lines standing clear of the
ground -- the canopy cards of a vegetation object, each a free line in no
group (RULINGS 2026-12-02a V1) -- wrote ONE FILE PER CARD: MMUN's
``vegetation3_02`` 15,933 of them on 1.0.607's rule, 33,560 on 1.0.608's,
and X-Plane hung loading the pack.

§9's own rule answers it (``placement_carrier.coarsen``): two pieces of one
placement are one file when their zeros agree within ``[placement]
split_tol_m`` AND they lie within ``coarsen_reach_m`` in plan (§16b (1)):
a split exists only where the terrain differs under the object.  The zero
is the one the file is written at (``zero``: the ground under the piece's
own footprint), read again on the joined file: a member it would move by
more than the tolerance leaves and keeps its own file.

Only a placement made wholly of FREE LINES is read (``placement_plan``):
no group's file and no group's zero is touched.  The walk is senior-first
(the piece with the most raws, then plan order) and "agree" is the span of
the whole file's zeros, never a chain of steps.
"""
from __future__ import annotations

import typing as _t

import numpy as np

from . import anchor_rule as _ar

__all__ = ["coarsen_own_ground", "walk"]

def coarsen_own_ground(pieces: _t.Sequence[_t.Sequence[int]],
                       zero: _t.Callable[[_t.Sequence[int]], "float | None"],
                       boxes: _t.Sequence["tuple | None"],
                       tol_m: float, reach_m: float) -> list[list[int]]:
    """``pieces`` (lists of raw indices) with the free-line pieces joined by
    §9's rule (module doc).  ``zero(piece)`` is the height the piece's file
    would be written at (``None``: unread) and ``boxes`` the plan box per
    raw index; the caller passes only a placement made wholly of free
    lines.  A piece whose zero or box does not read is returned as it was;
    ``tol_m <= 0`` or ``reach_m <= 0`` disarms."""
    out = [list(p) for p in pieces]
    if tol_m <= 0.0 or reach_m <= 0.0 or len(out) < 2:
        return out
    keep: list[list[int]] = []
    cand: list[tuple[list[int], float, tuple]] = []
    for p in out:
        bs = [boxes[i] for i in p if boxes[i]]
        z = zero(p) if len(bs) == len(p) else None
        if z is None:
            keep.append(p)
            continue
        cand.append((p, float(z), (min(b[0] for b in bs), min(b[1] for b in bs),
                                   max(b[2] for b in bs), max(b[3] for b in bs))))
    if len(cand) < 2:
        return out
    cand.sort(key=lambda c: (-len(c[0]), c[0][0]))
    for grp in walk(cand, tol_m, reach_m):
        keep.extend(_settle([cand[k] for k in grp], zero, tol_m))
    return keep


def walk(cand: _t.Sequence[tuple], tol_m: float, reach_m: float) -> list[list[int]]:
    """§9's senior-first join of ``cand`` (``(piece, zero, plan box)``,
    senior first): indices into ``cand``, one list per file -- a file's
    zeros span at most ``tol_m`` and each member lies within ``reach_m`` of
    it in plan (``soft_join`` reads it too)."""
    h0 = cand[0][2]
    ml, mo = _ar._m_per_deg(0.5 * (h0[0] + h0[2]))
    n = len(cand)
    lo, hi, hb = np.empty(n), np.empty(n), np.empty((n, 4))
    members: list[list[int]] = []
    for k, (_p, z, h) in enumerate(cand):
        g = len(members)
        if g:
            span = np.maximum(hi[:g], z) - np.minimum(lo[:g], z)
            dla = np.maximum(0.0, np.maximum(h[0] - hb[:g, 2], hb[:g, 0] - h[2])) * ml
            dlo = np.maximum(0.0, np.maximum(h[1] - hb[:g, 3], hb[:g, 1] - h[3])) * mo
            ok = np.flatnonzero((span <= tol_m) & (np.hypot(dla, dlo) <= reach_m))
            if len(ok):
                j = int(ok[0])
                lo[j], hi[j] = min(lo[j], z), max(hi[j], z)
                hb[j] = (min(hb[j, 0], h[0]), min(hb[j, 1], h[1]),
                         max(hb[j, 2], h[2]), max(hb[j, 3], h[3]))
                members[j].append(k)
                continue
        lo[g], hi[g], hb[g] = z, z, h
        members.append([k])
    return members


def _settle(group: _t.Sequence[tuple], zero: _t.Callable, tol_m: float
            ) -> list[list[int]]:
    """One joined file read at its own zero: a member that zero would move
    by more than ``tol_m`` keeps its own file."""
    rest, alone = list(group), []
    while len(rest) >= 2:        # each turn ends or sends a member out
        zg = zero(sorted(i for c in rest for i in c[0]))
        if zg is None:
            alone.extend(rest)
            rest = []
            break
        off = [c for c in rest if abs(c[1] - float(zg)) > tol_m]
        if not off:
            break
        alone.extend(off)
        rest = [c for c in rest if abs(c[1] - float(zg)) <= tol_m]
    files = [sorted(i for c in rest for i in c[0])] if rest else []
    return files + [list(c[0]) for c in alone]
