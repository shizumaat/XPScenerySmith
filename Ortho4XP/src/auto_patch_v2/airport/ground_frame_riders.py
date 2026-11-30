"""A STOCK ``OBJECT_MSL`` ROW ON AN ON-GROUND OR LIFTED FRAME MOVES WITH
IT (issue #1837; the relative sibling of #1252's ``frame_riders.rider_seats``).

KMCI: 716 library rows (``car_static_invar``, ``AreaFlood_Medium``) are
authored ``OBJECT_MSL`` on the decks of the pack's own garages
(``OBJECT``) and terminal (``OBJECT_AGL +8.5``).  #1252's rule reaches a
frame only through its elevation column (an ``OBJECT_MSL`` frame), so the
11d conversion put every one of them on the ground under the deck.

AN ``OBJECT`` / ``OBJECT_AGL`` FRAME HAS NO AUTHORED ZERO OF ITS OWN: it
stood ``y = 0`` on the terrain its author saw, plus its lift.  Its riders
SAY where that was: a row at ``E`` standing on the frame's surface ``y``
puts the author's frame zero at ``E - y``.  The witness is the geometry
and the rows, never a name:

* A row STANDS on a surface ``y`` at a trial zero ``Z`` when its height
  over the zero, ``h = E - Z``, is on it (``y <= h <= y + contact_m``,
  ``ground_rider_under_m`` of slack below) and no other surface of the frame is
  in ``(y, h + contact_m]`` -- a row inside a slab stands on its top.
* The frame's AUTHORED ZERO ``Z_F`` is the trial zero (one ``E - y`` of a
  row over it) that the most of its rows stand at (within ``ground_rider_fit_m``), among
  those within ``ground_rider_tol_m`` of the zero the build reads for it (``adapted_riders.
  frame_zero``: the zero its terrain was adapted for, else the surface at
  its origin plus its lift); ties go to the nearest.  One zero per ANCHOR
  FAMILY (origin and lift): the files of one model share it.
* A trial past that allowance is still ADMITTED when the frame explains
  the row it comes from better than the ground does: riding it moves the
  row less than converting it would (``|trial - build's zero| < |ground
  under the row - E|``; #2243).  The author's terrain can stand further
  off ours than the allowance where the ground falls away under a model
  -- BGGH's approach-light gantry, sunk ``OBJECT_AGL -80`` down a slope
  off a runway end, read our ground 2.3 m under the author's at its
  origin, and every light on its crossbars (``OBJECT_MSL 80``, ground
  14-70 m under them) converted to the ground.  A row on the ground
  under a roof is never lifted onto it (the roof's trial is a storey off,
  its conversion a terrain difference), and a storey misread stays
  refused by the vote: the true zero has every floor's rows, a storey
  off has only some, and a tie goes to the nearest.
* A row of the family that stands at ``Z_F``, or hangs ENCLOSED by its
  geometry there (a surface under it and one over it under its anchor --
  a ceiling light), is its content and moves by the family's seat delta,
  ``written zero - Z_F`` (per cut body: the body holding the triangle).
* A row whose anchor falls in a GAP of the family's plan (between two
  beams of an open truss, just off a deck's edge) is its content too where
  its height is EXACTLY a surface's (``ground_rider_fit_m``) within
  ``contact_m`` of it in plan, and riding moves it less than its
  conversion would (owner 2026-11-30: the lights stay as the author
  placed them on the gantry; #2243, BGGH's end bar, 0.2 m off the beam).
  It never votes: the rows over the surfaces put the zero.
* The rows of a SEATED GANTRY (``gantry_rows``) take its posts' one lift
  on top (``gantry_posts``, RULINGS 2026-11-30f).
* A family whose rows stand at no zero near the build's moves nobody, and
  a row over nothing converts as before.

The three numbers are ``structures.toml [placement] ground_rider_*``,
with their reasons.
"""
from __future__ import annotations

import math
import os
import typing as _t

import numpy as np
from shapely.geometry import Point, Polygon

from .frame_riders import _M_PER_DEG, MOVE_MIN_M, _Deck, _FrameMove, _local

__all__ = ["ground_rider_seats", "GROUND_RIDER", "Law", "law_of"]

#: the ``MslSeat.why`` this rule writes
GROUND_RIDER = "ground_frame_rider"

class Law(_t.NamedTuple):
    """``structures.toml [placement] ground_rider_*`` (their reasons are
    there): ``tol_m`` the witnessed zero's allowance off the build's (0
    disarms), ``fit_m`` the vote's exact-contact band, ``under_m`` how far
    a row may sit into its surface."""

    tol_m: float = 0.0
    fit_m: float = 0.0
    under_m: float = 0.0


def law_of(placement: _t.Any) -> Law:
    """The rule's :class:`Law` from a ``[placement]`` table."""
    return Law(float(placement.ground_rider_tol_m),
               float(placement.ground_rider_fit_m),
               float(placement.ground_rider_under_m))
_FRAME_KINDS = ("OBJECT", "OBJECT_AGL")


def _lift(row: _t.Any) -> float:
    return float(row.elevation or 0.0) if row.kind == "OBJECT_AGL" else 0.0


def _family_frames(rows: _t.Sequence[_t.Any], pack_root: str,
                   zeros: _t.Mapping[int, tuple[float, dict]],
                   surface: _t.Callable, authored: _t.Sequence[tuple]
                   ) -> dict[tuple, tuple[float, list[_FrameMove]]]:
    """``family key -> (build's zero, [frame])``: every ``OBJECT`` /
    ``OBJECT_AGL`` row of the pack with a static solid, its ``_FrameMove``
    carrying the WRITTEN zero (``zero``, by component on a cut frame); the
    build's zero is ``adapted_riders.frame_zero`` of the family."""
    from .adapted_riders import frame_zero
    from .pack import authored_source
    memo: dict[tuple[str, bool], "_Deck | None"] = {}
    out: dict[tuple, tuple[float, list[_FrameMove]]] = {}
    for i, row in enumerate(rows):
        if row.kind not in _FRAME_KINDS:
            continue
        res = str(row.def_path)
        if not res.lower().endswith(".obj"):
            continue
        whole, comps = zeros.get(i, (None, {}))
        mk = (res, bool(comps))          # a cut frame's riders read its components
        if mk not in memo:
            path, _r = authored_source(os.path.join(pack_root, res.lstrip("/")), pack_root)
            memo[mk] = (_Deck.read(path, components=mk[1])
                        if path and os.path.isfile(path) else None)
        deck = memo[mk]
        if deck is None:
            continue
        la, lo, lift = float(row.lat), float(row.lon), _lift(row)
        key = (round(la, 7), round(lo, 7), round(lift, 3))
        if key not in out:
            ref = frame_zero(surface, (la, lo), lift, authored)
            if ref is None:
                continue
            out[key] = (ref, [])
        if whole is None:
            g = surface(la, lo)
            if g is None:
                continue
            whole = float(g) + lift
        out[key][1].append(_FrameMove(i, la, lo, float(row.heading_deg), whole,
                                      deck, whole, dict(comps)))
    return {k: v for k, v in out.items() if v[1]}


def _surfaces(frames: _t.Sequence[_FrameMove], lat: float, lon: float
              ) -> list[tuple[float, _FrameMove, int]]:
    """``(authored y, frame, triangle)`` of every frame surface over the
    anchor, lowest first."""
    hits = []
    for f in frames:
        x, z = _local(f, lat, lon)
        if x * x + z * z > f.deck.reach ** 2:
            continue
        ys, tri = f.deck.heights(x, z)
        hits.extend((float(y), f, int(t)) for y, t in zip(ys, tri, strict=True))
    hits.sort(key=lambda h: h[0])
    return hits


def _stands(hits: _t.Sequence[tuple], h: float, contact_m: float,
            headroom_m: float, under_m: float) -> "tuple | None":
    """The surface a row at height ``h`` over the zero stands on within
    ``contact_m`` with no other surface up to ``headroom_m`` over it (a
    row inside a slab stands on its top; module doc), or ``None``."""
    under = [s for s in hits if s[0] - under_m <= h]
    if not under:
        return None
    top = under[-1]
    if h - top[0] > contact_m:
        return None
    if any(top[0] < s[0] <= h + headroom_m for s in hits):
        return None
    return top


def _enclosed(hits: _t.Sequence[tuple], h: float) -> "tuple | None":
    """The surface under a row hanging inside the frame at height ``h``
    (one under it and one over it), or ``None``."""
    under = [s for s in hits if s[0] <= h]
    return under[-1] if under and any(s[0] > h for s in hits) else None


def _beside(frames: _t.Sequence[_FrameMove], lat: float, lon: float, h: float,
            contact_m: float, fit_m: float) -> "tuple | None":
    """The surface EXACTLY at height ``h`` nearest in plan to an anchor
    over none (module doc: a gap of the plan), within ``contact_m``."""
    best: "tuple[float, tuple] | None" = None
    for f in frames:
        x, z = _local(f, lat, lon)
        d = f.deck
        near = np.flatnonzero(
            (d.lo[:, 0] - contact_m <= x) & (d.hi[:, 0] + contact_m >= x)
            & (d.lo[:, 1] - contact_m <= z) & (d.hi[:, 1] + contact_m >= z)
            & (np.abs(d.tris[:, :, 1] - h).max(axis=1) <= fit_m))
        for t in near:
            gap = Point(x, z).distance(Polygon(d.tris[t][:, [0, 2]]).buffer(0))
            if gap <= contact_m and (best is None or gap < best[0]):
                best = (gap, (float(d.tris[t][:, 1].mean()), f, int(t)))
    return None if best is None else best[1]


def _admitted(z: float, ref: float, e: float, g: "float | None", law: Law) -> bool:
    """Is the trial zero ``z`` (from a row at ``e`` over ground ``g``) a
    candidate: within the allowance of the build's zero ``ref``, or moving
    the row less than its conversion to the ground would (module doc)."""
    off = abs(z - ref)
    return off <= law.tol_m or (g is not None and off < abs(float(g) - e))


def _family_zero(ref: float, rows_hits: _t.Sequence[tuple[float, "float | None", list]],
                 contact_m: float, law: Law) -> "float | None":
    """THE AUTHORED ZERO ``Z_F`` (module doc), or ``None``.  Each row is
    ``(elevation, ground under it, surfaces over its anchor)``."""
    best: "tuple[int, float, float] | None" = None
    trials = sorted({round(e - s[0], 3) for e, g, hits in rows_hits for s in hits
                     if _admitted(e - s[0], ref, e, g, law)})
    for z in trials:
        n = sum(1 for e, _g, hits in rows_hits
                if _stands(hits, e - z, law.fit_m, contact_m, law.under_m))
        key = (n, -abs(z - ref), z)
        if n and (best is None or key > best):
            best = key
    return None if best is None else best[2]


def _post_lifts(rows: _t.Sequence[_t.Any], fams: _t.Mapping[tuple, tuple],
                best: _t.Mapping[int, tuple], gantry_zero: _t.Mapping[tuple, float],
                has_leg: "_t.Callable[[str], bool] | None", contact_m: float,
                law: Law) -> dict[tuple, float]:
    """``family key -> the lift its riders take`` of every seated gantry
    (``gantry_posts.post_lift``) over the highest plane a rider stands on."""
    from .gantry_posts import post_lift
    out: dict[tuple, float] = {}
    for key, zf in gantry_zero.items() if has_leg is not None else ():
        mine = [(i, h - zf) for i, (h, _mv, k) in best.items() if k == key]
        if mine:
            out[key] = post_lift(
                fams[key][1], max(y for _i, y in mine),
                [(rows[i], float(rows[i].elevation) - zf) for i, _y in mine],
                has_leg, contact_m=contact_m, fit_m=law.fit_m)
    return out


def ground_rider_seats(rows: _t.Sequence[_t.Any], candidates: _t.Iterable[int],
                       pack_root: str, zeros: _t.Mapping[int, tuple[float, dict]],
                       surface: _t.Callable, contact_m: float, law: Law,
                       authored: _t.Sequence[tuple] = (),
                       counts: "dict | None" = None,
                       gantry_rows: _t.AbstractSet[int] = frozenset(),
                       has_leg: "_t.Callable[[str], bool] | None" = None) -> tuple:
    """The ``MslSeat`` of every ``OBJECT_MSL`` row of ``candidates`` that
    stands on (or hangs enclosed in) an ``OBJECT`` / ``OBJECT_AGL`` frame of
    the pack at that frame's authored zero, moved by the frame's seat
    delta (module doc).  ``zeros`` is ``frame_riders._written_zeros``."""
    from ..model.placement import KIND_MSL, MslSeat
    cand = [i for i in candidates if 0 <= i < len(rows)
            and rows[i].kind == KIND_MSL and rows[i].elevation is not None]
    if not cand or not pack_root or contact_m <= 0.0 or law.tol_m <= 0.0:
        return ()
    fams = _family_frames(rows, pack_root, zeros, surface, authored)
    keys = list(fams)
    lat = np.array([fams[k][1][0].lat for k in keys])
    lon = np.array([fams[k][1][0].lon for k in keys])
    reach = np.array([max(f.deck.reach for f in fams[k][1]) for k in keys])
    over: dict[tuple, list[tuple[int, float, "float | None", list]]] = {}
    off: dict[tuple, list[int]] = {}        # in a family's reach, over none of it
    for i in cand:
        la, lo = float(rows[i].lat), float(rows[i].lon)
        e = (lon - lo) * _M_PER_DEG * math.cos(math.radians(la))
        n = (lat - la) * _M_PER_DEG
        near = [(keys[int(k)], _surfaces(fams[keys[int(k)]][1], la, lo))
                for k in np.flatnonzero(e * e + n * n <= reach * reach)]
        for key, hits in near:
            if not hits:
                off.setdefault(key, []).append(i)
        near = [(key, hits) for key, hits in near if hits]
        g = surface(la, lo) if near else None      # its conversion's ground
        for key, hits in near:
            over.setdefault(key, []).append((i, float(rows[i].elevation), g, hits))
    best: dict[int, tuple[float, float, tuple]] = {}        # row -> (height, move, family)
    gantry_zero: dict[tuple, float] = {}
    n_fams = 0
    for key, members in over.items():
        ref = fams[key][0]
        zf = _family_zero(ref, [(e, g, h) for _i, e, g, h in members], contact_m, law)
        if zf is None:
            continue
        n_fams += 1
        for i, e, _g, hits in members:
            s = (_stands(hits, e - zf, contact_m, contact_m, law.under_m)
                 or _enclosed(hits, e - zf))
            if s is None:
                continue
            y, f, tri = s
            if any(m.index in gantry_rows for m in fams[key][1]):
                gantry_zero[key] = zf
            move = f.move_of(tri) - zf      # the written zero under it
            if i not in best or zf + y > best[i][0]:
                best[i] = (zf + y, move, key)
        for i in off.get(key, ()):
            la, lo, e = float(rows[i].lat), float(rows[i].lon), float(rows[i].elevation)
            s = _beside(fams[key][1], la, lo, e - zf, contact_m, law.fit_m)
            g = surface(la, lo) if s is not None else None
            if s is None or i in best or g is None:
                continue
            move = s[1].move_of(s[2]) - zf
            if abs(move) < abs(float(g) - e):
                best[i] = (zf + s[0], move, key)
    lift = _post_lifts(rows, fams, best, gantry_zero, has_leg, contact_m, law)
    out = tuple(MslSeat(i, str(rows[i].def_path), float(rows[i].lon),
                        float(rows[i].lat), float(getattr(rows[i], "heading_deg", 0.0)),
                        float(rows[i].elevation) + mv + lift.get(key, 0.0), GROUND_RIDER)
                for i, (_h, mv, key) in sorted(best.items()))
    if counts is not None:
        counts["ground_riders_moved"] = len(out)
        counts["ground_rider_families"] = n_fams
        counts["ground_riders_still"] = sum(
            1 for _h, mv, key in best.values()
            if abs(mv + lift.get(key, 0.0)) <= MOVE_MIN_M)
    return out
