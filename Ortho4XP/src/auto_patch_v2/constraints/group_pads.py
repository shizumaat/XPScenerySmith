"""WHICH GROUP A PAD IS, AND AT WHAT LEVEL OF IT (spec ``one-seat-b1b-
20261204`` R1/R2; owner RULINGS 2026-12-04a (3), 2026-12-04b (1)).

OWNERSHIP BY PROVENANCE (R1).  A pad (its base ref, ``cluster_pad.
_base_ref``) belongs to the group holding most parts of the cluster(s) it
was minted for (``cluster_pad._face_map``'s pad -> clusters reading, the
clusters' part ids, the groups).  Only a pad no cluster minted goes to the
group most contact cells over it belong to.  A registered level
(``registries.landings``) belongs to its block's group.

A pad the slicer cut (``planar/low_slices``: a low level of ``source``
``underside``) and its block are the group's the slicer read them for (its
``gid``): the slicer and the seat derive one owner (spec one-seat-b2b C4).

ITS LEVEL (R2).  ``y_k`` is the plurality floor (``underside_map.
_floor_plane``) of the group's contact cells over the pad, on the GROUND
LINE (C1, RULINGS 2026-12-04i: a raised at-grade floor ``0 < y < one
storey`` reads ``0``, ``underside_levels.ground_line``); it is the pad's
OWN level only with :data:`LEVEL_CELLS_MIN` cells within :data:`LEVEL_DZ`
of the floor read (~50 m2: a floored level under that joins its neighbour, 12-04a (3)).
An unwitnessed pad takes the level of the group's nearest witnessed pad;
with none witnessed every pad of the group takes the plurality floor of all
the group's cells over them.  Two pads of one group sharing a vertex are ONE
level (the one with more evidence; listed ``no_riser``): a riser between
them is B2's.  A registered level reads its ``y`` as
``platform.landing_rows`` holds it: a group level (``air_xy``) its
``y_feet``; another lower level its block's ``y_k`` + ``y_lo``; a ramp
landing its block's ``y_k`` + ``y``."""
from __future__ import annotations

import dataclasses as _dc
import typing as _t
from collections import Counter

import numpy as np

__all__ = ["LEVEL_DZ", "LEVEL_CELLS_MIN", "FEET_M", "owned_pads"]

#: contact cells this close to a level stand on it (m)
LEVEL_DZ = 0.25
#: the least contact cells within LEVEL_DZ that make a pad's level its own
LEVEL_CELLS_MIN = 50
#: a contact cell this close to its pad's level stands on it (m)
FEET_M = 0.05
#: the least contact cells that give a pad no cluster minted to a group
OWN_CELLS_MIN = 4


@_dc.dataclass(frozen=True)
class _Pad:
    """One pad of a group: its key, faces ``(face id, ref)``, level ``yk``,
    contact cells over it and those within LEVEL_DZ of ``yk``, how the level
    was read (``own`` | ``nearest`` | ``group`` | ``no_riser`` |
    ``registered``) and, for a registered level, its block's key."""

    key: str
    faces: tuple[tuple[int, str], ...]
    yk: float
    cells: int
    evidence: int
    how: str
    block: "str | None" = None
    #: contact cells within FEET_M of ``yk``
    feet: int = 0


def _pad_key(ref: str) -> "str | None":
    """THE PAD IS ITS BASE REF (``model.planar.pad_base_ref``): a surplus
    piece ``ref#k`` is its pad; a strip, collar, bank or kerb is no flat
    level (a riser between levels) and is never pinned (``None``)."""
    head, _sep, tail = str(ref).partition("#")
    return head if not tail or tail.isdigit() else None


def _provenance(planar, law, airport, groups: _t.Mapping[int, int],
                skip: _t.Container[int]) -> dict[str, int]:
    """``cluster_pad._base_ref -> gid``: the group holding most parts of the
    clusters each pad was minted for."""
    from .cluster_pad import _face_map
    _got, by_ref, _y = _face_map(planar, law, airport, 0.0)
    pids_of = {str(c.id): tuple(getattr(c, "pids", ()) or ())
               for c in getattr(airport, "clusters", None) or ()}
    out: dict[str, int] = {}
    for base, cids in by_ref.items():
        votes: Counter = Counter()
        for cid in cids:
            pids = pids_of.get(cid) or pids_of.get(cid.rsplit("/", 1)[0], ())
            votes.update(groups[p] for p in pids if p in groups and groups[p] not in skip)
        if votes:
            out[base] = min(votes.items(), key=lambda kv: (-kv[1], kv[0]))[0]
    return out


def _cells_over(tree, keys: list, cells: _t.Mapping[int, list]
                ) -> dict[str, dict[int, np.ndarray]]:
    """``pad key -> gid -> contact heights`` of each group's cells over it."""
    from .group_seat import _faces_at
    out: dict[str, dict[int, list]] = {}
    for gid, cs in cells.items():
        e, n, h = (np.concatenate(a) for a in zip(*cs, strict=True))
        f = _faces_at(tree, e, n)
        for k in np.unique(f[f >= 0]):
            out.setdefault(keys[int(k)], {}).setdefault(gid, []).append(h[f == k])
    return {k: {g: np.concatenate(v) for g, v in by.items()} for k, by in out.items()}


def _level(hs: np.ndarray, storey: float = 0.0) -> tuple[float, int]:
    """``(y_k, evidence)``: the evidence counted at the floor read, then the
    ground line applied (C1)."""
    from ..airport.underside_levels import ground_line
    from ..geom.underside_map import _floor_plane
    y = round(_floor_plane(hs, 0.0), 3)
    return round(ground_line(y, storey), 3), int(np.sum(np.abs(hs - y) <= LEVEL_DZ))


def _levels(own: dict[str, tuple], geom: _t.Mapping[str, _t.Any],
            over: _t.Mapping[str, np.ndarray], storey: float = 0.0
            ) -> dict[str, tuple[float, int, str]]:
    """``key -> (y_k, evidence, how)`` over one group's pads (module doc,
    ITS LEVEL); ``own``: key -> (y_k, evidence) read on its own cells."""
    wit = {k: v for k, v in own.items() if v[1] >= LEVEL_CELLS_MIN}
    out: dict[str, tuple[float, int, str]] = {k: (y, c, "own") for k, (y, c) in wit.items()}
    rest = [k for k in geom if k not in wit]
    if not rest:
        return out
    if wit:
        for k in rest:
            near = min(wit, key=lambda w: (geom[k].distance(geom[w]), w))
            out[k] = (wit[near][0], own.get(k, (0.0, 0))[1], "nearest")
        return out
    hs = [over[k] for k in rest if k in over and len(over[k])]
    if not hs:
        return out
    yk, _c = _level(np.concatenate(hs), storey)
    for k in rest:
        out[k] = (yk, own.get(k, (0.0, 0))[1], "group")
    return out


def _no_riser(levels: dict[str, tuple[float, int, str]], verts: _t.Mapping[str, set]
              ) -> dict[str, tuple[float, int, str]]:
    """Pads of one group sharing a vertex are one level: each joined set
    takes the level of its pad with the most evidence (module doc)."""
    keys = sorted(levels)
    root = {k: k for k in keys}

    def find(k):
        while root[k] != k:
            root[k] = root[root[k]]
            k = root[k]
        return k
    owner: dict[int, str] = {}
    for k in keys:
        for v in verts.get(k, ()):
            if v in owner:
                root[find(k)] = find(owner[v])
            else:
                owner[v] = k
    comp: dict[str, list[str]] = {}
    for k in keys:
        comp.setdefault(find(k), []).append(k)
    out = dict(levels)
    for ks in comp.values():
        best = max(ks, key=lambda k: (levels[k][1], k))
        for k in ks:
            if abs(levels[k][0] - levels[best][0]) > 1e-6:
                out[k] = (levels[best][0], levels[k][1], "no_riser")
    return out


def _registered(lands: _t.Mapping[str, dict], rec: dict, block_yk: "float | None"
                ) -> "float | None":
    """A registered level's ``y_k`` (module doc), ``None`` unread."""
    if rec.get("air_xy") and rec.get("y_feet") is not None:
        return round(float(rec["y_feet"]), 3)
    if block_yk is None:
        return None
    y = rec.get("y_lo") if rec.get("kind") == "low_level" else rec.get("y")
    return None if y is None else round(block_yk + float(y), 3)


def owned_pads(planar, law, airport, groups: _t.Mapping[int, int], skip: _t.Container[int],
               cells: _t.Mapping[int, list]) -> dict[int, list[_Pad]]:
    """``gid -> its pads`` with their levels (module doc)."""
    from shapely.ops import unary_union

    from ..airport.airside_group_seat import storey_m
    from ..airport.underside_levels import SOURCE
    from shapely.strtree import STRtree

    from ..model.planar import face_vertex_set
    from .cluster_pad import _base_ref
    from .pads import _pad_polys
    polys = [p for p in _pad_polys(planar, law) if _pad_key(p[1]) is not None]
    if not polys:
        return {}
    keys = [str(_pad_key(p[1])) for p in polys]
    over = _cells_over(STRtree([p[3] for p in polys]), keys, cells)
    prov = _provenance(planar, law, airport, groups, skip)
    lands = getattr(getattr(planar, "registries", None), "landings", None) or {}
    storey = storey_m(law)
    owner: dict[str, int] = {}
    for p, k in zip(polys, keys, strict=True):
        if k in owner or k in lands:
            continue
        g = prov.get(_base_ref(p[1]))
        if g is None and k in over:
            g, hs = max(over[k].items(), key=lambda r: (len(r[1]), -r[0]))
            g = g if len(hs) >= OWN_CELLS_MIN else None
        if g is not None:
            owner[k] = g
    for rec in lands.values():
        g = rec.get("gid") if rec.get("source") == SOURCE else None
        blk = str(_pad_key(rec.get("block")) or "")
        if g is not None and int(g) not in skip and blk in keys and blk not in lands:
            owner[blk] = int(g)
    for k in lands:
        g = owner.get(str(_pad_key(lands[k].get("block")) or ""))
        if g is not None and k in keys:
            owner[k] = g
    faces: dict[str, list] = {}
    shapes: dict[str, list] = {}
    verts: dict[str, set] = {}
    for p, k in zip(polys, keys, strict=True):
        if k in owner:
            faces.setdefault(k, []).append((int(p[0]), str(p[1])))
            shapes.setdefault(k, []).append(p[3])
            verts.setdefault(k, set()).update(face_vertex_set(planar, planar.faces[p[0]]))
    by_gid: dict[int, list[str]] = {}
    for k, g in owner.items():
        by_gid.setdefault(g, []).append(k)
    out: dict[int, list[_Pad]] = {}
    for g, ks in sorted(by_gid.items()):
        plain = [k for k in ks if k not in lands]
        mine = {k: over[k][g] for k in plain if g in over.get(k, {})}
        own = {k: _level(hs, storey) for k, hs in mine.items()}
        lv = _no_riser(_levels(own, {k: unary_union(shapes[k]) for k in plain}, mine, storey),
                       {k: verts[k] for k in plain})
        pads = [_Pad(k, tuple(faces[k]), y, len(mine.get(k, ())), c, how, None,
                    int(np.sum(np.abs(mine[k] - y) <= FEET_M)) if k in mine else 0)
                for k, (y, c, how) in sorted(lv.items())]
        for k in sorted(set(ks) - set(plain)):
            blk = str(_pad_key(lands[k].get("block")) or "")
            yk = _registered(lands, lands[k], lv[blk][0] if blk in lv else None)
            if yk is not None:
                pads.append(_Pad(k, tuple(faces[k]), yk, len(over.get(k, {}).get(g, ())),
                                0, "registered", blk))
        if pads:
            out[g] = pads
    return out
