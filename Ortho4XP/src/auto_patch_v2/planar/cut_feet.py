"""WHAT STANDS IN A DECK'S CUT NEVER FLOATS (#2239, #2356 L4; owner sim read
2026-11-28T14:37Z: "where retaining walls lead down to a tunnel/cut, the
tunnel mouth (here the bridge object) sets the deepest part of the cut, even
if the retaining walls go deeper.  The central wall and curb running through
the tunnel must not float").

The floor of a corridor level under its own pack deck, which it hangs from
(``constraints/edge_floor._own_deck_seat``), was level at the frame's LOWEST
solid; the walls and the central wall of a deck that follows a sloping road
stand on their own feet, up to 0.7 m over it (CYYZ T).  :func:`footed` reads
the feet of the frame's columns that cover the middle of the cut
(``airport/cut_faces``) along the axis, and the least straight floor that
runs at or over every one of them: :attr:`Tunnel.feet`.  The floor rows
follow it (``constraints/structures``), and so does the ground beside a
grouped mouth's wings, which is never deeper than the mouth it leads to
(:func:`at_mouth`, ``planar/wing_cut``).

Nothing here names a pack, a resource or an airport.
"""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

import numpy as np
from shapely.geometry import LineString, Point

from ..airport.cut_faces import TOUCH_M, cut_triangles
from .deck_walls import _REACH_FRAC

__all__ = ["footed", "at_mouth"]


def _own_decks(decks: _t.Sequence, tn) -> list:
    mine = {str(i) for i in tn.objects} if tn.source == "object" else set()
    return [db for db in decks or () if mine & {str(db.object_id), *map(str, db.members)}]


def _feet(tris, axis: LineString, half: float, bottom: float, top: float, step: float,
          grade: float) -> list[tuple[float, float]]:
    """``(s, the highest foot)`` of the columns covering the middle between
    ``bottom`` and ``top`` across the corridor and rising from near the
    bottom (``deck_walls``: what hangs from the deck stands on nothing),
    every ``step`` between its ends; one no neighbour runs on from at
    ``grade`` (a wall's end at a skew) is no foot of the cut."""
    out = []
    mid, near = 0.5 * (bottom + top), bottom + _REACH_FRAC * (top - bottom)
    n = max(1, int(axis.length // step))
    for k in range(1, n):               # (its ends cut a wall's end at a skew)
        s = axis.length * k / n
        a, b = (np.array(axis.interpolate(q).coords[0])
                for q in (max(0.0, s - 0.5), min(axis.length, s + 0.5)))
        d = (b - a) / max(float(np.hypot(*(b - a))), 1e-12)
        sec = tris.section(axis.interpolate(s).coords[0], (-d[1], d[0]), -half, half, top)
        low = [float(sec.segs[c, 0, 1].min()) for c in sec.columns() if sec.at(c, mid)]
        low = [z for z in low if z <= near]
        if low:
            out.append((s, max(low)))
    return [a for k, a in enumerate(out) if any(
        abs(a[1] - b[1]) <= grade * abs(a[0] - b[0]) + TOUCH_M
        for b in out[max(0, k - 1):k] + out[k + 1:k + 2])]


def footed(tunnels: _t.Sequence, objects, cache, law, decks) -> tuple[list, list[str]]:
    """``(tunnels, notes)``: each corridor hanging from its own deck with the
    feet of what stands in it (module doc); every other as it was."""
    ob = law.tables.structures.tunnel.object
    tol = float(law.tables.emit.materiality.elevation_m)
    by_id = {str(o.id): o for o in objects or ()}
    out, notes = [], []
    for tn in tunnels:
        own = _own_decks(decks, tn)
        axis = LineString(tn.axis) if len(tn.axis) >= 2 else None
        if not own or axis is None or cache is None \
                or axis.length < float(ob.hull_min_length_m) \
                or tn.climb_from_s < axis.length - float(ob.wall_sample_m):
            out.append(tn)
            continue
        ids = {str(i) for db in own for i in (db.object_id, *db.members)}
        bottom = min(float(db.bottom_y) for db in own)
        top = min(0.5 * (float(db.top_a) + float(db.top_b)) for db in own)
        half = float(tn.half_width_m)
        tris = cut_triangles([by_id[i] for i in sorted(ids & by_id.keys())], cache, law,
                             axis.buffer(half), dict.fromkeys(ids, 0.0))
        got = [] if tris is None else _feet(tris, axis, half, bottom, top,
                                            float(ob.wall_sample_m),
                                            float(law.tables.structures.tunnel.ramp_max_grade))
        if len(got) < 2:
            out.append(tn)
            continue
        s, y = (np.array(q) for q in zip(*got, strict=True))
        slope = float(np.polyfit(s, y, 1)[0]) if np.ptp(s) > 0.0 else 0.0
        base = float((y - slope * s).max())
        lift = [max(0.0, base + slope * q - bottom) for q in (0.0, axis.length)]
        if max(lift) <= tol:
            out.append(tn)
            continue
        out.append(_dc.replace(tn, feet=(0.0, lift[0], axis.length, lift[1])))
        notes.append(f"{tn.id}: what stands in the cut stands {y.min() - bottom:.2f} to "
                     f"{y.max() - bottom:.2f} m over the frame's lowest solid: its floor runs "
                     f"{lift[0]:.2f} to {lift[1]:.2f} m over it, along it (#2239)")
    return out, notes


def at_mouth(tunnels: _t.Sequence, deck_id: str, members: _t.Collection[str]
             ) -> "_t.Callable[[float, float], float] | None":
    """The least level over the mouth's floor beside deck ``deck_id``'s
    mouths: its corridor's own feet there, or ``None`` with none read."""
    ids = {str(deck_id), *map(str, members)}
    for tn in tunnels:
        if getattr(tn, "feet", ()) and ids & {str(i) for i in tn.objects}:
            axis = LineString(tn.axis)
            s0, a, s1, b = tn.feet

            def lift(x: float, y: float) -> float:
                t = (float(axis.project(Point(x, y))) - s0) / max(s1 - s0, 1e-9)
                return a + min(1.0, max(0.0, t)) * (b - a)
            return lift
    return None
