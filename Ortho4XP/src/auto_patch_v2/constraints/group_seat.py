"""ONE SEAT PER OBJECT GROUP, CHOSEN BETWEEN THE STAGES, AND ITS PADS PINNED
TO IT (owner RULINGS 2026-12-04a (0)/(4), 12-04b, 12-04c, 12-04d; spec
``docs/specs/one-seat-mechanism-20261204.md`` §5 steps 3-4, round B1).

The airside is solved first (stage 1).  Between the stages every object
group takes ONE zero ``z0`` -- the height of its members' authored ``y = 0``
-- and every pad face the group stands on is pinned at ``z0 + y_k``, ``y_k``
the underside level the group's ground contacts stand at over that face.
Stage 2 then grades roads, lots and ground to the pads; the airside never
moves (its vertices are stage 2's constants and are never pinned here).

THE GROUPS (12-04b (1)): the footprint view's groups (``Airport.partition.
footprint``) with every CUT connector parted out as a group of its own
(``footprint_view.cut_groups``, exactly the object stage's
``placement_plan._cut_view``): a long thin connector links nothing and takes
no seat (12-04c: the bridge code skews it to its buildings).  A free line
(fence, hedge, free-standing wall) is in no group and takes no pad (12-04d).
A group is read through the underside maps of its clusters
(``Airport.undersides``, ``airport/unit_underside``): each map belongs to the
group most of its cluster's parts are in.

THE SEAT, in the owner's order (12-04b (2)):

1. ``held`` -- a pad the group stands on is a HELD block: the pavement
   solve welded it to the airside at its datum ``D`` (09-30f; spec §3, kept
   unchanged), so ``z0 = D - y_k`` of the held pad with the most contact
   cells; any other held pad of the group at another zero is reported
   (``multi``) and keeps its hold.
   ``airside`` -- else the group's LARGEST contact with airside: its perimeter
   stations on, or within :data:`TOUCH_M` of, rolled-on pavement, read on
   stage 1's solved levels (``group_level.witness_terms``' reading), each a
   zero ``airside z - y``; zeros within :data:`LEVEL_DZ` are one contact
   level, and ``z0`` is the median of the level the most stations stand at.
   Every other level is a contact the airside must reach (12-04a (4)): it is
   REPORTED with its zero (``multi``), never acted on here.
2. ``groundside`` -- else its largest contact with groundside pavement
   (roads, lots; a road ending on one of its pads is one): STAGE 2 places
   the group (:data:`FREE`), rigid, where that pavement reaches it within
   its grades; ``z0`` is read back off the solved pad.
3. ``ground`` -- else the median ``ground - y`` over its ground contacts.

A building near an apron but not touching it is not seated from it
(12-04b (5)).

THE PINS (spec §5 step 4, B1 on today's regions): a pad (its faces, one
ref) takes the group most of the contact cells over it belong to, and
``y_k`` their plurality floor (``underside_map._floor_plane``) -- a level
today's map drew for a storey (``registries.landings``) keeps that storey's
``y``.  A HELD pad keeps its hold (it seated the group).  Each rim vertex of the face that is
a stage-2 unknown is pinned (``Linear`` both sides, as
``group_level._pin_rigid`` does); a vertex stage 1 levelled, a vertex a hard
``Pin`` holds, or a vertex two faces ask different levels of is not -- it is
counted.  A face whose apron edge stage 1 levelled off ``z0 + y_k`` (by
more than :data:`FEET_M`), that welds a stage-2 apron plateau or a
structure (a tunnel ramp, a wall), or that a road runs out to (a landing), is not
pinned at all: the airside holds it (23a); the seat lists it ``unpinned``.
Every row whose vertices are then all pinned or constant is dead
and leaves the set (a pad datum, a flat plate, a cap within the pad): the
pins name those values.

Nothing here names a pack, an object or an airport."""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

import numpy as np

from ..law import Law
from ..model.constraints import Linear, Source
from ..model.planar import PlanarMap

__all__ = ["TOUCH_M", "LEVEL_DZ", "REPORT_KEY", "GroupSeat", "seat_groups",
           "FREE", "pin_pads", "group_seat_rewrite", "log_line", "published"]

#: the airside / pavement touch (``group_level.TOUCH_M``, the object stage's)
TOUCH_M = 1.0
#: two contact zeros this close are one contact level (m)
LEVEL_DZ = 0.25
#: the least contact cells that make a pad face a group's
FACE_CELLS_MIN = 4
#: the most stations a contact piece reads the surface at, and the most
#: cells the ground median reads the DEM at
READ_MAX = 256
#: a contact cell this close to its pad's level stands on it (m)
FEET_M = 0.05
#: the least stations (cells, for a held pad) an other contact is reported with
MULTI_MIN = 3
#: the seats STAGE 2 places: the pads keep their own rows, rigid to each other
FREE = frozenset({"groundside"})
#: the key of the stage-2 report and of the published seats
REPORT_KEY = "group_seat"
#: two pins on one vertex further apart than this leave it unpinned (m)
SAME_M = 0.01
GEN = "group_seat"
#: a HARD head at the pad's own tier (``[design] hard_rulings``, the relax
#: order's pad row): the head ``group_level``'s pins carry
RULING = ("structures.building_pad platform plane (RULINGS 2026-12-04a/b one seat "
          "per group: the pad at z0 + y_k)")
_PROBES = ((0.0, 0.0), (1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0))


@_dc.dataclass(frozen=True)
class GroupSeat:
    """One group's seat: its id, zero, rule (``held`` | ``airside`` |
    ``groundside`` | ``ground``), part ids, pinned pad faces ``(face id, ref, y_k)``, its
    other airside contact pieces ``(stations, their zero)`` (12-04a (4))
    and the stations of the contact that seated it."""

    gid: int
    z0: float
    source: str
    pids: tuple[int, ...]
    faces: tuple[tuple[int, str, float], ...] = ()
    multi: tuple[tuple[int, float], ...] = ()
    stations: int = 0
    #: ``(contact cells over its pads, those within FEET_M of their pad's y_k)``
    feet: tuple[int, int] = (0, 0)


def _groups(airport: _t.Any, law: Law) -> "tuple[dict[int, int], frozenset[int]]":
    """``(pid -> gid, connector gids)``: the view's groups, CUT connectors
    parted out as their own (12-04c), free lines left out (12-04d)."""
    from ..airport import footprint_connector as _fcv
    from ..airport import footprint_view as _fv
    from ..law.tables import footprint_touch_m
    part = getattr(airport, "partition", None)
    view = getattr(part, "footprint", None)
    if view is None:
        return {}, frozenset()
    groups = {p: g for p, g in view.group_of().items() if g != _fv.FREE}
    cut = [v for v in (_fcv.verdicts_of(part) or ()) if not v.solid]
    touch = footprint_touch_m(law) if cut else 0.0
    if touch <= 0.0:
        return groups, frozenset()
    out = _fv.cut_groups(part, groups, _fcv.cut_pids(cut), touch,
                         own=[v.pids for v in cut])
    return out, frozenset(out[p] for v in cut for p in v.pids if p in out)


def _map_groups(airport: _t.Any, groups: _t.Mapping[int, int],
                skip: _t.Container[int]) -> dict[tuple, int]:
    """``map key -> gid``: the group most of the map's cluster parts are in."""
    from collections import Counter
    pids_of = {str(c.id): frozenset(getattr(c, "pids", ()) or ())
               for c in getattr(airport, "clusters", None) or ()}
    out: dict[tuple, int] = {}
    for key, m in (getattr(airport, "undersides", None) or {}).items():
        pids = frozenset().union(*(pids_of.get(u, frozenset())
                                   for u in str(m.unit).split("+")))
        votes = Counter(groups[p] for p in pids if p in groups and groups[p] not in skip)
        if votes:
            out[key] = votes.most_common(1)[0][0]
    return out


def _cells(m: _t.Any) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(e, n, y)`` of a map's ground-contact cells (tread, else foot)."""
    g = m.layers
    h = np.where(np.isfinite(g.tread), g.tread, g.foot)
    ii, jj = np.nonzero(np.asarray(m.plan, dtype=bool) & np.isfinite(h))
    e, n = g.centres(ii, jj)
    return np.asarray(e, float), np.asarray(n, float), np.asarray(h[ii, jj], float)


def _levels(z: np.ndarray) -> np.ndarray:
    """A level label per zero: sorted zeros less than :data:`LEVEL_DZ`
    apart are one contact level."""
    order = np.argsort(z)
    lab = np.empty(len(z), dtype=int)
    lab[order] = np.concatenate(([0], np.cumsum(np.diff(z[order]) > LEVEL_DZ)))
    return lab


def _faces_at(tree: _t.Any, e: np.ndarray, n: np.ndarray) -> np.ndarray:
    """Per point the index into the tree's geometries covering it, else -1."""
    import shapely
    out = np.full(len(e), -1, dtype=np.int64)
    if tree is None or not len(e):
        return out
    pi, fi = tree.query(shapely.points(e, n), predicate="intersects")
    out[pi] = fi
    return out


class _Surface:
    """The planar map read at points: faces' roles, stage 1's levels (the
    barycentric reading ``group_level.witness_terms`` takes) and the DEM."""

    def __init__(self, planar: PlanarMap, law: Law, airport: _t.Any,
                 levels: _t.Mapping[int, float]) -> None:
        from shapely.strtree import STRtree

        from ..law import tables as _T
        from .face_index import FaceIndex
        self.fi = FaceIndex(planar, law)
        self.tree = STRtree(self.fi._polys) if self.fi._polys else None
        roles = [planar.faces[f].role for f in self.fi._fids]
        rolled = _T.rolled_on_roles(law)
        pave = set(_T.pavement_roles(law))
        ground = {r for r in pave - set(rolled) if not _T.is_rigid_role(law, r)}
        self.air = np.fromiter((r in rolled for r in roles), bool, len(roles))
        self.gs = np.fromiter((r in ground for r in roles), bool, len(roles))
        from ..model.planar import face_vertex_set
        #: the vertices groundside pavement faces carry (a road ending ON a pad)
        self.gs_vertices = set().union(*(face_vertex_set(planar, f)
                                         for f in planar.faces.values() if f.role in ground))
        self.levels, self.dem = levels, airport.dem

    def touching(self, e: np.ndarray, n: np.ndarray, kind: np.ndarray
                 ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """``(hit, x, y)``: whether each point stands on, or within
        :data:`TOUCH_M` of, a face of ``kind``, and the probe that found it."""
        hit = np.zeros(len(e), bool)
        x, y = e.copy(), n.copy()
        if not len(kind):
            return hit, x, y
        for dx, dy in _PROBES:
            px, py = e + dx * TOUCH_M, n + dy * TOUCH_M
            f = _faces_at(self.tree, px, py)
            new = ~hit & (f >= 0) & kind[np.maximum(f, 0)]
            x[new], y[new], hit = px[new], py[new], hit | new
        return hit, x, y

    def airside_z(self, x: float, y: float) -> "float | None":
        """Stage 1's level at ``(x, y)`` over its own vertices, or ``None``."""
        t = [(int(v), float(w)) for v, w in self.fi.terms_at((float(x), float(y))) or ()
             if int(v) in self.levels]
        tot = sum(w for _v, w in t)
        return sum(w * float(self.levels[v]) for v, w in t) / tot if t and tot > 0 else None

    def ground(self, x: float, y: float) -> "float | None":
        """The DEM at ``(x, y)``, or ``None`` off it."""
        try:
            z = self.dem.z(float(x), float(y))
        except Exception:
            return None
        return None if z is None or z != z else float(z)


def _thin(idx: np.ndarray) -> np.ndarray:
    k = max(1, -(-len(idx) // READ_MAX))
    return idx[::k]


def _contact_seat(e, n, h, hit, x, y, read
                  ) -> "tuple[float, int, list[tuple[int, float]]] | None":
    """The LARGEST contact's zero -- the median ``read - y`` of the contact
    level (:func:`_levels`) the most stations stand at -- its stations, and
    every other level's ``(stations, median)``, largest first."""
    at = _thin(np.nonzero(hit)[0])
    got = [(z - float(h[i])) for i in at if (z := read(x[i], y[i])) is not None]
    if not got:
        return None
    z = np.asarray(got, dtype=float)
    lab = _levels(z)
    out = sorted(((int((lab == k).sum()), float(np.median(z[lab == k])))
                  for k in np.unique(lab)), key=lambda r: (-r[0], r[1]))
    return out[0][1], out[0][0], out[1:]


def _pad_key(ref: str) -> "str | None":
    """THE PAD IS ITS BASE REF (``model.planar.pad_base_ref``): a surplus
    piece ``ref#k`` is its pad; a strip, collar, bank or kerb is no flat
    level (a riser between levels) and is never pinned (``None``)."""
    head, _sep, tail = str(ref).partition("#")
    return head if not tail or tail.isdigit() else None


def _owned_faces(planar: PlanarMap, law: Law, cells: _t.Mapping[int, list]
                 ) -> "tuple[dict[int, list[tuple[int, str, float, int]]], dict[int, list[int]]]":
    """``(gid -> [(face id, ref, y_k, cells)], gid -> [cells, cells within
    FEET_M of y_k])``: each PAD (its faces, read as one: :func:`_pad_key`)
    goes to the group most of the contact cells over it belong to (at least
    :data:`FACE_CELLS_MIN`), ``y_k`` their plurality floor -- one level per
    pad, as today's regions are drawn (B1)."""
    from shapely.strtree import STRtree

    from ..geom.underside_map import _floor_plane
    from .pads import _pad_polys
    pads = [p for p in _pad_polys(planar, law) if _pad_key(p[1]) is not None]
    if not pads:
        return {}, {}
    tree = STRtree([p[3] for p in pads])
    key = [_pad_key(p[1]) for p in pads]
    by_pad: dict[str, dict[int, list[np.ndarray]]] = {}
    for gid, cs in cells.items():
        e, n, h = (np.concatenate(a) for a in zip(*cs, strict=True))
        f = _faces_at(tree, e, n)
        for k in np.unique(f[f >= 0]):
            by_pad.setdefault(key[int(k)], {}).setdefault(gid, []).append(h[f == k])
    out: dict[int, list[tuple[int, str, float, int]]] = {}
    feet: dict[int, list[int]] = {}
    for k, by in by_pad.items():
        gid, hs = max(((g, np.concatenate(v)) for g, v in by.items()),
                      key=lambda r: (len(r[1]), -r[0]))
        if len(hs) < FACE_CELLS_MIN:
            continue
        yk = round(_floor_plane(hs, 0.0), 3)
        got = feet.setdefault(gid, [0, 0])
        got[0] += len(hs)
        got[1] += int(np.sum(np.abs(hs - yk) <= FEET_M))
        out.setdefault(gid, []).extend((int(p[0]), str(p[1]), yk, len(hs))
                                       for p, q in zip(pads, key, strict=True) if q == k)
    return out, feet


def _landing_levels(planar: PlanarMap, faces: _t.Mapping[int, list]
                    ) -> dict[int, list[tuple[int, str, float, int]]]:
    """``faces`` with a LEVEL'S pad (``planar.registries.landings``: a
    group's lower level, a held block's lower or upper level) at the level
    today's region was drawn for: a group level's ``y_feet``, else its
    block's ``y_k`` plus its ``y`` (``platform.landing_rows``: ``z = D +
    y``).  A level whose block is not the same group's pad is left to
    today's rows (dropped here)."""
    lands = getattr(getattr(planar, "registries", None), "landings", None) or {}
    if not lands:
        return dict(faces)
    out: dict[int, list[tuple[int, str, float, int]]] = {}
    for gid, own in faces.items():
        yk_of = {_pad_key(r): yk for _f, r, yk, _c in own}
        keep = []
        for f, r, yk, c in own:
            rec = lands.get(_pad_key(r))
            if rec is None:
                keep.append((f, r, yk, c))
            elif rec.get("y_feet") is not None:
                keep.append((f, r, round(float(rec["y_feet"]), 3), c))
            elif rec.get("y") is not None and rec.get("block") in yk_of:
                keep.append((f, r, round(yk_of[rec["block"]] + float(rec["y"]), 3), c))
        out[gid] = keep
    return out


def _held(planar: PlanarMap, law: Law, levels: _t.Mapping[int, float]) -> dict[int, float]:
    """``face id -> D``: every pad face holding a held block's datum column
    (``model.platform.datum_vertices``), at stage 1's level of it -- the
    pavement solve's weld of that pad to the airside (09-30f), kept."""
    from ..model.planar import face_vertex_set
    from ..model.platform import datum_vertices
    col = {int(v) for v in datum_vertices(planar, law).values() if int(v) in levels}
    out: dict[int, float] = {}
    for fid, f in (getattr(planar, "faces", None) or {}).items():
        hit = col & face_vertex_set(planar, f)
        if hit:
            out[int(fid)] = float(levels[min(hit)])
    return out


def _seat_of(surf: _Surface, st: list, cs: list, held: list, paved: bool = False
             ) -> "tuple | None":
    """``(z0, rule, other airside contacts, stations)`` of one group by the
    owner's order (module doc), or ``None`` with no ground under it.
    ``held``: ``[(D - y_k, cells)]`` of the held pads the group owns;
    ``paved``: a groundside pavement face ends on one of its pads (a shared
    vertex), a groundside contact the stations may not reach."""
    if held:
        held = sorted(held, key=lambda r: -r[1])
        return held[0][0], "held", [(c, z) for z, c in held[1:]], held[0][1]
    e, n, h = (np.concatenate(a) for a in zip(*st, strict=True))
    if len(e):
        hit, x, y = surf.touching(e, n, surf.air)
        got = _contact_seat(e, n, h, hit, x, y, surf.airside_z)
        if got is not None:
            return got[0], "airside", got[2], got[1]
        hit, x, y = surf.touching(e, n, surf.gs)
        got = _contact_seat(e, n, h, hit, x, y, surf.ground)
        if got is not None:
            return got[0], "groundside", (), got[1]
    ce, cn, ch = (np.concatenate(a) for a in zip(*cs, strict=True))
    zs = [z - float(ch[i]) for i in _thin(np.arange(len(ce)))
          if (z := surf.ground(ce[i], cn[i])) is not None]
    return (float(np.median(zs)), "groundside" if paved else "ground", (), 0) if zs else None


def seat_groups(planar: PlanarMap, law: Law, airport: _t.Any,
                levels: _t.Mapping[int, float]) -> list[GroupSeat]:
    """Every group's seat and the pad faces it owns (module doc)."""
    from ..model.planar import face_vertex_set
    groups, conn = _groups(airport, law)
    maps = getattr(airport, "undersides", None) or {}
    by_map = _map_groups(airport, groups, conn)
    if not by_map:
        return []
    cells: dict[int, list] = {}
    stations: dict[int, list] = {}
    for key, gid in by_map.items():
        m = maps[key]
        cells.setdefault(gid, []).append(_cells(m))
        stations.setdefault(gid, []).append((np.asarray(m.e, float), np.asarray(m.n, float),
                                             np.asarray(m.h, float)))
    faces, feet = _owned_faces(planar, law, cells)
    faces = _landing_levels(planar, faces)
    held = _held(planar, law, levels)
    held_keys = {_pad_key(f.ref) for fid, f in planar.faces.items() if fid in held}
    pids_of: dict[int, list[int]] = {}
    for p, g in groups.items():
        pids_of.setdefault(g, []).append(int(p))
    surf = _Surface(planar, law, airport, levels)
    out: list[GroupSeat] = []
    for gid in sorted(cells):
        own = faces.get(gid, ())
        paved = any(face_vertex_set(planar, planar.faces[f]) & surf.gs_vertices
                    for f, _r, _yk, _c in own)
        seat = _seat_of(surf, stations[gid], cells[gid],
                        [(held[f] - yk, c) for f, _r, yk, c in own if f in held], paved)
        if seat is None:
            continue
        z0, src, multi, nst = seat
        multi = [(c, z) for c, z in multi if c >= MULTI_MIN]
        out.append(GroupSeat(int(gid), round(float(z0), 3), src,
                             tuple(sorted(pids_of.get(gid, ()))),
                             tuple(sorted((f, r, yk) for f, r, yk, _c in own
                                          if _pad_key(r) not in held_keys)),
                             tuple((int(s), round(float(z), 3)) for s, z in multi), int(nst),
                             tuple(feet.get(gid, (0, 0)))))
    return out


def _row_vertices(row: _t.Any) -> tuple[int, ...]:
    if hasattr(row, "terms"):
        return tuple(int(v) for v, _c in row.terms)
    if hasattr(row, "group"):
        return tuple(int(v) for v in row.group)
    if hasattr(row, "a"):
        return (int(row.a), int(row.b))
    return (int(row.v),)


def _pins(planar: PlanarMap, seats: _t.Sequence[GroupSeat], const: _t.Container[int],
          held: _t.Container[int], levels: _t.Mapping[int, float],
          soft: _t.Mapping[int, str] = _t.cast(_t.Mapping[int, str], {}),
          runout: _t.Container[str] = ()) -> tuple[dict, int, list[float], dict]:
    """``(vertex -> (its seat, y_k, ref), riser vertices, |constant - z0 -
    y_k|, gid -> [(face, why)] left unpinned)``: a vertex two pads (or two
    groups) ask different levels of is a riser and is left out.  A face is
    left to stage 2 whole when it welds a stage-2 airside or a structure
    vertex (``soft``, :func:`_welded`), is a landing a road runs out to at
    its grade (``runout``), or a stage-1 constant on it stands more than
    :data:`FEET_M` off ``z0 + y_k`` (``"apron"``): the airside holds that
    edge, and a pinned interior would fold the pad against it (23a)."""
    from ..model.planar import face_vertex_set
    want: dict[int, list[tuple[GroupSeat, float, str]]] = {}
    dev: list[float] = []
    back: dict[int, list[tuple[int, str]]] = {}
    for s in seats:
        for fid, ref, yk in s.faces:
            vs = face_vertex_set(planar, planar.faces[fid])
            off = [abs(float(levels[v]) - s.z0 - yk) for v in vs if v in const]
            dev.extend(off)
            why = ("runout" if ref in runout else
                   next((soft[v] for v in vs if v in soft),
                        "apron" if off and max(off) > FEET_M else None))
            if why:
                back.setdefault(s.gid, []).append((fid, why))
                continue
            for v in vs:
                if v not in const and v not in held:
                    want.setdefault(v, []).append((s, yk, ref))
    out: dict[int, tuple[GroupSeat, float, str]] = {}
    riser = 0
    for v, ts in want.items():
        zs = [s.z0 + yk for s, yk, _r in ts]
        if max(zs) - min(zs) > SAME_M or len({s.gid for s, _y, _r in ts}) > 1:
            riser += 1
        else:
            out[v] = ts[0]
    return out, riser, dev, back


def _two_sided(terms: tuple, rhs: float, src: Source) -> tuple[Linear, Linear]:
    return (Linear(terms, None, rhs, src),
            Linear(tuple((v, -c) for v, c in terms), None, -rhs, src))


def _runout_pads(planar: PlanarMap) -> frozenset[str]:
    """The pads a road runs out to at its own grade
    (``registries.landing_runouts``, #711): the landing code levels them."""
    reg = getattr(getattr(planar, "registries", None), "landing_runouts", None) or {}
    return frozenset(str(r["landing"]) for r in reg.values()
                     if isinstance(r, dict) and r.get("landing"))


def _welded(planar: PlanarMap, law: Law, cs: _t.Any, const: _t.Container[int]
            ) -> dict[int, str]:
    """``vertex -> why`` a pad face carrying it is left to stage 2: a stage-2
    airside vertex (``"plateau"``: an apron plateau stage 2 places from its
    building) or a structure's (``"structure"``: a tunnel ramp or wall the
    structure code shapes), and every vertex a row ties to one."""
    from ..law.tables import airside_stage_roles, is_structure_role
    from ..model.planar import face_vertex_set
    air = airside_stage_roles(law)
    out: dict[int, str] = {}
    for f in planar.faces.values():
        why = ("structure" if is_structure_role(law, f.role)
               else "plateau" if f.role in air else None)
        if why:
            for v in face_vertex_set(planar, f):
                if why == "structure" or v not in const:
                    out.setdefault(v, why)
    seed = dict(out)
    for name in ("diffs", "flats", "bands", "offsets", "linears"):
        for r in getattr(cs, name):
            vs = _row_vertices(r)
            why = next((seed[v] for v in vs if v in seed), None)
            if why:
                for v in vs:
                    out.setdefault(v, why)
    return out


def pin_pads(planar: PlanarMap, law: Law, seats: _t.Sequence[GroupSeat], cs: _t.Any,
             levels: _t.Mapping[int, float], free: _t.Collection[int] = ()
             ) -> "tuple[_t.Any, dict]":
    """``cs`` with every pad face of ``seats`` at ``z0 + y_k`` (module doc,
    THE PINS), and the counts.  A seat that STAGE 2 places (:data:`FREE`:
    the level its groundside pavement reaches) is held RIGID instead -- each
    vertex at its ``y_k`` over the group's datum vertex, the counts'
    ``datums`` (gid -> (vertex, y_k)) -- and keeps its rows.  ``free``:
    stage 1's vertices a rewrite before this one handed to stage 2 (no
    constants).  A vertex an airside face carries (stage 1's roles, a
    stage-2 apron plateau included) is never pinned: airside is king (23a)."""
    from ..law.tables import airside_stage_roles
    from ..model.planar import face_vertex_set
    const = {int(v) for v in levels} - {int(v) for v in free}
    air = airside_stage_roles(law)
    keep_out = {int(p.v) for p in cs.pins}.union(*(
        face_vertex_set(planar, f) for f in planar.faces.values() if f.role in air))
    soft = _welded(planar, law, cs, const)
    runout = _runout_pads(planar)
    at, riser, dev, back = _pins(planar, seats, const, keep_out, levels, soft, runout)
    pins = {v: s.z0 + yk for v, (s, yk, _r) in at.items() if s.source not in FREE}
    fixed = const | set(pins)

    def _live(row: _t.Any) -> bool:
        vs = _row_vertices(row)
        return not (any(v in pins for v in vs) and all(v in fixed for v in vs))
    kept = {f: tuple(r for r in getattr(cs, f) if _live(r))
            for f in ("diffs", "flats", "bands", "offsets", "linears")}
    dead = sum(len(getattr(cs, f)) - len(r) for f, r in kept.items())
    rows: list[Linear] = []
    datums: dict[int, tuple[int, float]] = {}
    for v, (s, yk, ref) in sorted(at.items()):
        src = Source(GEN, RULING, (f"group_seat:g{s.gid}", ref))
        if v in pins:
            rows.extend(_two_sided(((v, 1.0),), pins[v], src))
            continue
        d, yd = datums.setdefault(s.gid, (v, yk))
        if d != v:
            rows.extend(_two_sided(((v, 1.0), (d, -1.0)), yk - yd, src))
    kept["linears"] = (*kept["linears"], *rows)
    return _dc.replace(cs, **kept), {
        "pinned": len(pins), "rigid": len(at) - len(pins), "riser_vertices": riser,
        "dead_rows": dead, "constant_off": sum(1 for d in dev if d > SAME_M),
        "unpinned": {k: sum(1 for b in back.values() for _f, w in b if w == k)
                     for k in ("apron", "plateau", "structure", "runout")},
        "datums": datums, "back": back}


def group_seat_rewrite(planar: PlanarMap, law: Law, airport: _t.Any, cs: _t.Any,
                       levels: _t.Mapping[int, float],
                       free: _t.Collection[int] = ()) -> "tuple[_t.Any, dict]":
    """BETWEEN THE STAGES: every group seated (:func:`seat_groups`) and its
    pads pinned (:func:`pin_pads`).  The report carries the seats
    (``seats``, :func:`published`'s input) and the counts."""
    seats = seat_groups(planar, law, airport, levels)
    rep: dict[str, _t.Any] = {"seats": tuple(_record(s) for s in seats),
                              "groups": len(seats)}
    if not seats:
        return cs, rep
    cs, counts = pin_pads(planar, law, seats, cs, levels, free)
    datums, back = counts.pop("datums"), counts.pop("back")
    rep["seats"] = tuple(
        {**r, **({"datum": list(datums[r["gid"]])} if r["gid"] in datums else {}),
         **({"unpinned": [[f, w] for f, w in back[r["gid"]]]} if r["gid"] in back else {})}
        for r in rep["seats"])
    rep.update(counts,
               by_source={k: sum(1 for s in seats if s.source == k)
                          for k in ("held", "airside", "groundside", "ground")},
               faces=sum(len(s.faces) for s in seats),
               multi=sum(1 for s in seats if s.multi),
               feet=[sum(s.feet[0] for s in seats), sum(s.feet[1] for s in seats)])
    return cs, rep


def log_line(icao: str, rep: _t.Mapping[str, _t.Any]) -> str:
    """One say-line of the rewrite's report."""
    keep = {k: v for k, v in rep.items() if k != "seats"}
    return f"[{icao}] group seats (RULINGS 2026-12-04a/b): {keep}"


def _record(s: GroupSeat) -> dict:
    return {"gid": s.gid, "z0": s.z0, "source": s.source, "stations": s.stations,
            "feet": list(s.feet),
            "faces": [list(f) for f in s.faces], "multi": [list(m) for m in s.multi]}


def published(records: _t.Iterable[_t.Mapping[str, _t.Any]], airport: _t.Any,
              law: Law, surf: _t.Any = None) -> tuple[dict, ...]:
    """THE REBAKE PLAN'S ``group_seats``: the rewrite's records (its report's
    ``seats``) each with its group's part ids -- ``{"gid", "z0", "source",
    "stations", "feet", "pids", "faces": [[face, ref, y_k]], "multi":
    [[stations, z0]]}``, ``z0`` the MSL height of every member's authored
    ``y = 0``.  A seat stage 2 placed (``datum``: [vertex, y_k]) reads its
    ``z0`` off the solved ``surf`` (``emit/graded.GradedSurface``)."""
    recs = tuple(records or ())
    if not recs:
        return ()
    groups, _conn = _groups(airport, law)
    pids_of: dict[int, list[int]] = {}
    for p, g in groups.items():
        pids_of.setdefault(int(g), []).append(int(p))
    z = ({int(v.id): float(v.z) for v in getattr(surf, "vertices", ()) or ()}
         if any("datum" in r for r in recs) else {})
    out = []
    for r in recs:
        r = dict(r)
        d = r.pop("datum", None)
        if d is not None and int(d[0]) in z:
            r["z0"] = round(z[int(d[0])] - float(d[1]), 3)
        out.append({**r, "pids": sorted(pids_of.get(int(r["gid"]), ()))})
    return tuple(out)
