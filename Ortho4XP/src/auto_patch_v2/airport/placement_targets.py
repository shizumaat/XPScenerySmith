"""A BODY THE CARRIER SEARCH LEFT BARE RIDES WHAT IT IS WELDED TO (issue
#127; spec ``object-placement-spec.md`` flat-pad §7).

:func:`welded_carriers` reads the weld off the plan's PART contacts;
:func:`weld_own_ground` reads it off the AUTHORED GEOMETRY of one
placement's pieces, for the pieces that hold no part (#1146, lane lseat,
``docs/findings/seating-lseat.md`` §2).  The carrier question itself
(``_footless_targets``) and what its answer cuts (``_carrier_pieces``) are
``placement_body``'s — ONE implementation; the second copy that lived here
was unreachable and is deleted (lane ``v2trim``, RULINGS 2026-10-04c (2)).

NO LAW CONSTANT LIVES HERE.
"""
from __future__ import annotations

import typing as _t

from . import placement_carrier as _pc

__all__ = ["welded_carriers", "weld_own_ground", "pieces_touch"]


def welded_carriers(targets: _t.Sequence[_t.AbstractSet[int]],
                    carrier_of: _t.Mapping[int, _pc.Candidate],
                    contacts: _t.Iterable[tuple[int, int]],
                    ) -> dict[int, tuple[_pc.Candidate, str]]:
    """Issue #127 (flat-pad spec §7): A BODY THE SEARCH LEFT ON ITS OWN
    GROUND RIDES WHAT IT IS WELDED TO.

    §15's search offers only FOOTED candidates, so a footless facade
    whose one weld is to a body that is itself CARRIED (HECA T3: the
    ``glass_blue_2`` panes welded to ``T2_Brick`` b4, which rests on
    ``door`` b27) found nothing it may stand on and fell to §16 (3)'s
    own ground — the design surface under its own footprint, 1.1-1.4 m
    over the zero its wall was written at, a seam the eye reads across a
    2 mm weld.  The weld is the stronger evidence: the pack authored the
    two parts touching, so they share ONE carrier.

    ``targets`` are the part-id sets of the bodies with no carrier;
    ``carrier_of`` maps every part id already placed to the candidate its
    body is written on (a footed body's own pids to itself, a carried
    body's to its carrier); ``contacts`` is the unit's ε-contact graph
    (welds only, never abutments).  A target takes the carrier holding
    the MOST of its welds (ties: the carrier with the most feet, then
    member, then group).  The walk is breadth-first in ROUNDS read from
    a snapshot, so two facades welded to each other share the carrier of
    whichever reaches a placed body first, and the answer never depends
    on the order the targets are listed.  Targets welded to nothing
    placed are absent from the result and keep their own ground.

    ``{target index: (carrier, why)}``."""
    adj: dict[int, set[int]] = {}
    for a, b in contacts:
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    placed = dict(carrier_of)
    out: dict[int, tuple[_pc.Candidate, str]] = {}
    hops = 0
    while True:
        hops += 1
        new: dict[int, tuple[_pc.Candidate, str]] = {}
        for ti, pids in enumerate(targets):
            if ti in out:
                continue
            votes: dict[int, list] = {}
            for p in pids:
                for q in adj.get(p, ()):
                    if q in pids:
                        continue
                    c = placed.get(q)
                    if c is None:
                        continue
                    v = votes.setdefault(id(c), [0, c])
                    v[0] += 1
            if not votes:
                continue
            n, c = min(votes.values(),
                       key=lambda v: (-v[0], -v[1].feet, v[1].member,
                                      v[1].group))
            new[ti] = (c, f"welded ({n} part contact(s), hop {hops}) to a "
                          f"body written on it")
        if not new:
            return out
        for ti, (c, _w) in new.items():
            for p in targets[ti]:
                placed.setdefault(p, c)
        out.update(new)


def _body_tris(b: _t.Any, cutter: _t.Any) -> "_t.Any":
    """The piece's authored triangles as an ``(n, 3, 3)`` array — its own
    cut triangles, else its whole components' — or ``None``."""
    import numpy as np
    if cutter is None or not cutter._read():
        return None
    rows = list(b.tris or ())
    if not rows:
        comps = cutter._comps
        tl = [comps[c].tris for c in (b.components or ()) if 0 <= c < len(comps)]
        if not tl:
            return None
        rows = np.concatenate(tl)
    ix = np.asarray(rows, dtype=np.int64).reshape(-1, 3)
    return cutter._geom.vertices[ix][:, :, :3].astype(float)


def _near(pts: "_t.Any", tris: "_t.Any", eps: float, chunk: int = 256) -> bool:
    """Does any point of ``pts`` come within ``eps`` of any of ``tris``
    (exact point-to-triangle distance, ``contact``'s row test)?"""
    import numpy as np

    from .contact import _point_tri_dist2_rows
    lo, hi = tris.reshape(-1, 3).min(axis=0) - eps, tris.reshape(-1, 3).max(axis=0) + eps
    pts = pts[((pts >= lo) & (pts <= hi)).all(axis=1)]
    if not len(pts):
        return False
    tlo, thi = tris.min(axis=1), tris.max(axis=1)
    pts = pts[np.argsort(pts[:, 0])]
    for s in range(0, len(pts), chunk):
        p = pts[s:s + chunk]
        keep = ((tlo <= p.max(axis=0) + eps) & (thi >= p.min(axis=0) - eps)).all(axis=1)
        t = tris[keep]
        if not len(t):
            continue
        pi = np.repeat(np.arange(len(p)), len(t))
        ti = np.tile(np.arange(len(t)), len(p))
        d2 = _point_tri_dist2_rows(p[pi], t[ti, 0], t[ti, 1], t[ti, 2])
        if (d2 <= eps * eps).any():
            return True
    return False


def pieces_touch(ta: "_t.Any", tb: "_t.Any", eps: float) -> bool:
    """Two pieces' authored triangles ``(n, 3, 3)`` TOUCH: a vertex of
    either comes within ``eps`` of a triangle of the other (owner RULINGS
    2026-10-22o: "touch or even come within a meter")."""
    import numpy as np
    a0, a1 = ta.reshape(-1, 3).min(axis=0), ta.reshape(-1, 3).max(axis=0)
    b0, b1 = tb.reshape(-1, 3).min(axis=0), tb.reshape(-1, 3).max(axis=0)
    if (a0 > b1 + eps).any() or (b0 > a1 + eps).any():
        return False
    return _faces_near(np.unique(ta.reshape(-1, 3), axis=0), ta,
                       np.unique(tb.reshape(-1, 3), axis=0), tb, eps)


def _faces_near(ua: "_t.Any", ta: "_t.Any", ub: "_t.Any", tb: "_t.Any",
                eps: float) -> bool:
    """:func:`pieces_touch` past its box test, each piece's distinct
    vertices ``u*`` given (computed once a piece, not once a pair)."""
    return _near(ua, tb, eps) or _near(ub, ta, eps)


class _Boxes:
    """The pieces of one placement for :func:`weld_own_ground`'s pair
    test: each piece's box and distinct vertices read ONCE, and the pieces
    whose boxes come within ``eps`` of one piece's found in one array
    test (MMUN's Cancun pack: thousands of own-ground pieces, and the
    per-pair Python test ran past an hour — the "hang" of 1.0.583).
    :meth:`touch` is :func:`pieces_touch` exactly."""

    def __init__(self, tri: _t.Mapping[int, _t.Any], eps: float) -> None:
        import numpy as np
        self._tri, self._eps = tri, float(eps)
        self._keys = list(tri)                  # the caller's order
        flat = [tri[k].reshape(-1, 3) for k in self._keys]
        self._lo = np.array([f.min(axis=0) for f in flat]).reshape(-1, 3)
        self._hi = np.array([f.max(axis=0) for f in flat]).reshape(-1, 3)
        self._row = {k: n for n, k in enumerate(self._keys)}
        self._uniq: dict[int, _t.Any] = {}

    def overlapping(self, i: int) -> list[int]:
        """The pieces (``i`` among them) whose boxes are within ``eps`` of
        ``i``'s, in the caller's order — :func:`pieces_touch`'s own
        first rejection, for all of them at once."""
        import numpy as np
        n, e = self._row[i], self._eps
        ok = ~((self._lo[n] > self._hi + e).any(axis=1)
               | (self._lo > self._hi[n] + e).any(axis=1))
        return [self._keys[m] for m in np.flatnonzero(ok)]

    def _u(self, k: int) -> _t.Any:
        import numpy as np
        if k not in self._uniq:
            self._uniq[k] = np.unique(self._tri[k].reshape(-1, 3), axis=0)
        return self._uniq[k]

    def touch(self, i: int, j: int) -> bool:
        """:func:`pieces_touch` of two pieces whose boxes overlap."""
        return _faces_near(self._u(i), self._tri[i], self._u(j), self._tri[j],
                           self._eps)


def _zero(b: _t.Any) -> "float | None":
    a = b.anchor
    return None if a.surface_z is None else float(a.surface_z) - float(a.y_zero)


def _follows_own(b: _t.Any, follow_own: _t.AbstractSet[int]) -> bool:
    comps = tuple(getattr(b, "components", ()) or ())
    return bool(follow_own) and bool(comps) and all(c in follow_own for c in comps)


def weld_own_ground(record: _t.Any, m: _t.Any, cutter: _t.Any, counts: dict,
                    tol_m: float = 0.05,
                    follow_own: _t.AbstractSet[int] = frozenset(),
                    fixed: "_t.Callable[[_t.Any], bool] | None" = None) -> _t.Any:
    """#1146 (owner RULINGS 2026-10-22o on the pieces of ONE placement): an
    OWN-GROUND piece (§16 (3), ``footless_own_ground``) moves with the
    pieces its authored geometry touches within ``open_frame_seat.TOUCH_M``.

    KLAX's elevated rail is one placement whose atoms (§16d (4)) touch face
    to face with no shared vertex — §16c (6) binds by VERTEX — and hold no
    part, so no part weld (:func:`welded_carriers`) or unit chain sees them;
    each asked its own carrier, fell to its own ground, and the rail stood
    in pieces up to 2.5 m apart.  Here the touching own-ground pieces form
    components (transitively); each component takes the zero of the piece
    it touches that the law DID seat (carried, unit-carried, deck, footed —
    the one with the most triangles), else of its own piece the terrain
    witness stood on our terrain (``terrain_base``: a building, #2250 round
    2 -- LGKR ``tile_AP3_07``'s roof kept its authored y 30 m over its own
    ground and its walls, seated on the hill, were welded up to it), else
    of its own largest piece.  Only
    own-ground pieces move: a carried piece keeps its carrier's zero (a
    material file's pieces on two buildings stay on their buildings).

    ``follow_own`` (owner RULINGS 2026-12-03d): the member's components
    whose own-ground pieces ``own_ground_coarsen`` joins (the free lines
    of a placement made wholly of them, the soft groups) FOLLOW THEIR OWN
    GROUND: a body made only of them is out of the weld -- it neither
    moves nor anchors a weld (MMUN ``vegetation3_02``: a coarsened file of
    ground cards welded to a touching body 1.3 m above its ground).

    ``fixed`` (spec one-seat A1, RULINGS 2026-12-04b (1)): a body it
    accepts is at its group's one zero -- it may anchor a weld, never move."""
    from .open_frame_seat import TOUCH_M, at_zero
    from .placement_file import OWN_GROUND
    from .terrain_base import TERRAIN_CARRIED
    bodies = record.bodies
    own = [i for i, b in enumerate(bodies)
           if str(b.anchor.reason).startswith(OWN_GROUND) and _zero(b) is not None
           and (fixed is None or not fixed(b))]
    zs = [z for z in (_zero(b) for b in bodies) if z is not None]
    if not own or len(zs) < 2 or max(zs) - min(zs) <= tol_m:
        return record
    tri = {i: _body_tris(b, cutter) for i, b in enumerate(bodies)
           if _zero(b) is not None and not _follows_own(b, follow_own)}
    tri = {i: t for i, t in tri.items() if t is not None and len(t)}
    own = [i for i in own if i in tri]
    own_set = set(own)          # membership per pair: a list was O(own)
    up = {i: i for i in tri}

    def find(i: int) -> int:
        while up[i] != i:
            up[i] = up[up[i]]
            i = up[i]
        return i
    seated: dict[int, list[int]] = {}
    boxes = _Boxes(tri, TOUCH_M)
    for i in own:
        for j in boxes.overlapping(i):
            if j == i or (j in own_set and j < i):
                continue
            if j in own_set and find(i) == find(j):
                continue
            if not boxes.touch(i, j):
                continue
            if j in own_set:
                up[find(i)] = find(j)
            else:
                seated.setdefault(i, []).append(j)
    comp: dict[int, list[int]] = {}
    for i in own:
        comp.setdefault(find(i), []).append(i)
    target: dict[int, float] = {}
    for mem in comp.values():
        anchors = sorted({j for i in mem for j in seated.get(i, ())})
        terrain = [i for i in mem if TERRAIN_CARRIED in str(bodies[i].anchor.reason)]
        pick = max(anchors or terrain or mem, key=lambda k: (len(tri[k]), -k))
        if len(mem) < 2 and not anchors:
            continue
        z = _zero(bodies[pick])
        for i in mem:
            if abs(_zero(bodies[i]) - z) > tol_m:
                target[id(bodies[i])] = z
    if not target:
        return record
    counts["own_ground_welded_bodies"] = counts.get("own_ground_welded_bodies", 0) + len(target)
    counts["own_ground_weld_groups"] = counts.get("own_ground_weld_groups", 0) + len(
        {round(z, 3) for z in target.values()})
    out = record
    for z in sorted(set(target.values())):
        out = at_zero(out, m, z, lambda b, _z=z: target.get(id(b)) == _z,
                       f"welded to the pieces it touches at {z:.2f} (#1146, RULINGS 2026-10-22o)")
    return out
