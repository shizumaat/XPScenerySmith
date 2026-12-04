"""ONE SEAT PER OBJECT GROUP, CHOSEN BETWEEN THE STAGES, AND ITS PADS PINNED
TO IT (owner RULINGS 2026-12-04a (0)/(4), 12-04b, 12-04c, 12-04d; spec
``docs/specs/one-seat-mechanism-20261204.md`` §5 steps 3-4, round B1, and its
fix round ``one-seat-b1b-20261204`` R1-R7).

The airside is solved first (stage 1).  Between the stages every object
group takes ONE zero ``z0`` -- the height of its members' authored ``y = 0``
-- and every pad it owns is pinned at ``z0 + y_k``, ``y_k`` the underside
level of the group over that pad.  Stage 2 then grades roads, lots and
ground to the pads; the airside never moves (its vertices are stage 2's
constants and are never pinned here).

THE GROUPS (12-04b (1)): the footprint view's groups with every CUT
connector parted out as a group of its own (``footprint_view.cut_groups``,
the object stage's ``placement_plan._cut_view``; 12-04c).  A free line is in
no group (12-04d).  A group holding a cut connector or a part of a frame
another rule seats whole takes no seat (``constraints/group_routing``, R5).
A group is read through the underside maps of its clusters: each map
belongs to the group most of its cluster's parts are in.

THE PADS (``constraints/group_pads``, R1/R2): a pad is the group's whose
cluster it was minted for, at the level of the group's contact cells over
it (its own with ~50 m2 of evidence, else its nearest witnessed pad's);
two pads of one group sharing a vertex are one level.

THE SEAT, in the owner's order (12-04b (2), R4):

1. ``airside`` -- the 23b FOUNDATION FLOOR of the group's largest airside
   share (``constraints/group_floor``: ``floor_plane`` of ``airside z - y``
   over the share's stand-side walled feet on airside pavement, on stage
   1's levels -- the object stage's own reading).
   ``held`` -- else, a pad the group owns is a HELD block: the pavement
   solve welded it to the airside at its datum ``D`` (09-30f), so ``z0 = D
   - y_k`` of the held pad with the most contact cells.  Every other
   witness (another share's floor, another held pad) is reported
   (``multi``).  Witnesses more than one storey apart are a SEAT CONFLICT
   (R6, 12-04a (4)): the group is not seated, pinned or published, and the
   build says so.
2. ``groundside`` -- else its largest contact with groundside pavement
   (roads, lots; a road ending on one of its pads is one): STAGE 2 places
   the group (:data:`FREE`), rigid, where that pavement reaches it within
   its grades; ``z0`` is read back off the solved pad.
3. ``ground`` -- else the median ``ground - y`` over its ground contacts.

A building near an apron but not touching it is not seated from it
(12-04b (5)).

THE PINS (B1 on today's regions): each rim vertex of an owned pad that is a
stage-2 unknown is pinned (``Linear`` both sides, as ``group_level.
_pin_rigid`` does); a vertex stage 1 levelled, a vertex a hard ``Pin``
holds, an airside face's vertex, or a vertex two groups ask different
levels of is not -- it is counted (``riser_vertices``).  A HELD pad keeps
its hold, and so does a registered level of it (``landing``).  A pad whose
apron edge stage 1 levelled off ``z0 + y_k`` (by more than :data:`FEET_M`),
that welds a stage-2 apron plateau or a structure, or that a road runs out
to, is not pinned: the seat lists it ``unpinned`` (R7).  A row of the pad
heads (the pad tier of ``[design] hard_conflict_ranks`` and
``pads.FLAT_RULING``) whose vertices this module all pins or ties is dead
(R3: the step between two pads of one group is lawful, 12-04b (1)).

THE PUBLICATION (R5): ``group_seats`` carries only the seats the patch
enforced -- a pad pinned or tied, or a held pad; the others are reported
(``unenforced``) and the object stage seats them itself.

Nothing here names a pack, an object or an airport."""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

import numpy as np

from ..law import Law
from ..model.constraints import Linear, Source
from ..model.planar import PlanarMap
from .group_pads import FEET_M, LEVEL_CELLS_MIN, LEVEL_DZ

__all__ = ["TOUCH_M", "LEVEL_DZ", "REPORT_KEY", "GroupSeat", "seat_groups",
           "FREE", "pin_pads", "group_seat_rewrite", "log_line", "published", "warnings_of"]

#: the airside / pavement touch (``group_level.TOUCH_M``, the object stage's)
TOUCH_M = 1.0
#: the most stations a contact piece reads the surface at, and the most
#: cells the ground median reads the DEM at
READ_MAX = 256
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
    #: ``(face id, why)`` of its pads left to today's rows (``landing``: a
    #: registered level of its held block)
    kept: tuple[tuple[int, str], ...] = ()
    #: ``(face id, ref)`` of its held pads WITNESSED at their own level
    #: (R2: ``LEVEL_CELLS_MIN`` cells): they enforce the seat.  An
    #: unwitnessed held pad's ``D - y_k`` is a fallback guess the object stage
    #: reads better off the feet (one-seat bar 4), so it does not publish
    held: tuple[tuple[int, str], ...] = ()


def _groups(airport: _t.Any, law: Law) -> "tuple[dict[int, int], frozenset[int]]":
    """``(pid -> gid, connector gids)``: THE OBJECT STAGE'S GROUPS
    (``footprint_view.cut_view``, so A1 and this seat name the same groups):
    each CUT connector, a long thin one with its supports
    (``connector_track``, 12-04c/g), parted out as its own group; free lines
    left out (12-04d)."""
    from ..airport import footprint_connector as _fcv
    from ..airport import footprint_view as _fv
    from ..law.tables import footprint_touch_m
    part = getattr(airport, "partition", None)
    if getattr(part, "footprint", None) is None:
        return {}, frozenset()
    groups, decks = _fv.plan_groups(part), frozenset()
    if any(not v.solid for v in _fcv.verdicts_of(part) or ()):
        span = float(law.tables.structures.placement.connector_span_m)
        groups, decks = _fv.cut_view(part, groups, span, footprint_touch_m(law))
    groups = {p: g for p, g in groups.items() if g != _fv.FREE}
    return groups, frozenset(g for g in set(groups.values()) if _fv.group_root(g) in decks)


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


def _seat_of(surf: _Surface, st: list, cs: list, floor: _t.Any, held: list,
             paved: bool = False) -> "tuple | None":
    """``(z0, rule, other witnesses, stations)`` of one group by the
    owner's order (module doc), or ``None`` with no ground under it.
    ``floor``: its largest share's airside floor (``group_floor._ShareFloor``)
    or ``None``; ``held``: ``[(D - y_k, cells)]`` of its held pads;
    ``paved``: a groundside pavement face ends on one of its pads (a shared
    vertex), a groundside contact the stations may not reach."""
    held = sorted(held, key=lambda r: -r[1])
    if floor is not None:
        return floor.z0, "airside", [(c, z) for z, c in held], floor.feet
    if held:
        return held[0][0], "held", [(c, z) for z, c in held[1:]], held[0][1]
    e, n, h = (np.concatenate(a) for a in zip(*st, strict=True))
    if len(e):
        hit, x, y = surf.touching(e, n, surf.gs)
        got = _contact_seat(e, n, h, hit, x, y, surf.ground)
        if got is not None:
            return got[0], "groundside", (), got[1]
    ce, cn, ch = (np.concatenate(a) for a in zip(*cs, strict=True))
    zs = [z - float(ch[i]) for i in _thin(np.arange(len(ce)))
          if (z := surf.ground(ce[i], cn[i])) is not None]
    return (float(np.median(zs)), "groundside" if paved else "ground", (), 0) if zs else None


def _conflict(gid: int, wits: _t.Sequence[tuple], storey: float, grade: float
              ) -> "dict | None":
    """R6 (owner RULINGS 2026-12-04e): the group's airside witnesses
    ``(zero, cells, kind, plan geometry)`` -- its floor and each held pad's
    ``D - y_k`` -- more than one storey apart AND closer than the airside
    pavement can join at its grade cap (``grade`` x their plan distance) are
    a seat conflict: the worst such pair, with the nearest points of the two
    contacts (``xy``); ``None`` when every pair is lawful."""
    from shapely.ops import nearest_points
    worst = None
    for i, a in enumerate(wits):
        for b in wits[i + 1:]:
            gap = abs(a[0] - b[0])
            if storey <= 0.0 or gap <= storey:
                continue
            d = float(a[3].distance(b[3]))
            if gap <= grade * d or (worst is not None and gap - grade * d <= worst[0]):
                continue
            lo, hi = (a, b) if a[0] <= b[0] else (b, a)
            pl, ph = nearest_points(lo[3], hi[3])
            worst = (gap - grade * d, {
                "gid": int(gid), "zeros": [round(lo[0], 3), round(hi[0], 3)],
                "gap": round(gap, 3), "dist_m": round(d, 1), "cells": [lo[1], hi[1]],
                "by": [lo[2], hi[2]], "xy": [[pl.x, pl.y], [ph.x, ph.y]]})
    return None if worst is None else worst[1]


def _witnesses(floor: _t.Any, held: _t.Sequence[tuple], xy: _t.Mapping[int, tuple]
               ) -> list[tuple]:
    """``[(zero, cells, kind, geometry)]``: the floor's witness feet and each
    held pad's rim (``held``: ``(D - y_k, cells, vertices)``)."""
    from shapely.geometry import MultiPoint
    out = [(floor.z0, floor.feet, "floor", MultiPoint(list(floor.xy)))] \
        if floor is not None and floor.xy else []
    out.extend((z, c, "held", MultiPoint([xy[v] for v in vs if v in xy]))
               for z, c, vs in held)
    return [w for w in out if not w[3].is_empty]


def warnings_of(rep: "_t.Mapping[str, _t.Any] | None") -> list[str]:
    """The WARNING lines of a rewrite's seat conflicts (owner RULINGS
    2026-12-04e (2)): the engine's warning path (``auto_patch/driver``,
    ``UI.loud_warning``) says each once -- a defect report, never a mode."""
    return [f"object group g{c['gid']} meets the airside at {c['zeros'][0]} m "
            f"({c['by'][0]}, {c['at'][0]}) and {c['zeros'][1]} m ({c['by'][1]}, "
            f"{c['at'][1]}): {c['gap']} m apart over {c['dist_m']} m, more than the "
            f"pavement can join within grade -- the group is not seated (RULINGS "
            f"2026-12-04e: fix the grouping or the pavement grading/classification)"
            for c in (rep or {}).get("conflicts", ())]


def _feet(pads: _t.Sequence[_t.Any]) -> tuple[int, int]:
    return (sum(p.cells for p in pads), sum(p.feet for p in pads))


def seat_groups(planar: PlanarMap, law: Law, airport: _t.Any,
                levels: _t.Mapping[int, float], out_rep: "dict | None" = None
                ) -> list[GroupSeat]:
    """Every group's seat and the pads it owns (module doc).  ``out_rep``
    takes the routed groups (``routed``) and the seat conflicts
    (``conflicts``)."""
    from ..airport.airside_group_seat import storey_m
    from ..model.planar import face_vertex_set
    from .group_floor import group_floors, share_floors
    from .group_pads import owned_pads
    from .group_routing import routed_groups
    from .precedence import view
    rep = out_rep if out_rep is not None else {}
    groups, conn = _groups(airport, law)
    routed = routed_groups(planar, airport, groups)
    rep["routed"] = {"connector": len(conn),
                     **{w: sum(1 for g, x in routed.items() if x == w and g not in conn)
                        for w in ("adapted", "soft")}}
    skip = conn | frozenset(routed)
    maps = getattr(airport, "undersides", None) or {}
    by_map = _map_groups(airport, groups, skip)
    if not by_map:
        return []
    cells: dict[int, list] = {}
    stations: dict[int, list] = {}
    for key, gid in by_map.items():
        m = maps[key]
        cells.setdefault(gid, []).append(_cells(m))
        stations.setdefault(gid, []).append((np.asarray(m.e, float), np.asarray(m.n, float),
                                             np.asarray(m.h, float)))
    pads = owned_pads(planar, law, airport, groups, skip, cells)
    held_d = _held(planar, law, levels)
    surf = _Surface(planar, law, airport, levels)
    floors = group_floors(share_floors(airport, law, {p: g for p, g in groups.items()
                                                      if g in cells}, surf))
    storey = storey_m(law)
    grade = float(law.tables.common.pavement_max_grade)
    vxy = view(planar, law).xy
    pids_of: dict[int, list[int]] = {}
    for p, g in groups.items():
        pids_of.setdefault(g, []).append(int(p))
    out: list[GroupSeat] = []
    conflicts = rep.setdefault("conflicts", [])
    rep["no_riser"] = sum(1 for ps in pads.values() for p in ps if p.how == "no_riser")
    for gid in sorted(cells):
        own = pads.get(gid, ())
        hp = {p.key for p in own if p.how != "registered"
              and any(f in held_d for f, _r in p.faces)}
        held = [(next(held_d[f] for f, _r in p.faces if f in held_d) - p.yk, p.cells)
                for p in own if p.key in hp]
        bad = _conflict(gid, _witnesses(floors.get(gid), [
            (z, c, set().union(*(face_vertex_set(planar, planar.faces[f])
                                 for f, _r in p.faces)))
            for (z, c), p in zip(held, [p for p in own if p.key in hp], strict=True)],
            vxy), storey, grade)
        if bad is not None:
            to_ll = airport.frame.transformers()[1]
            conflicts.append({**bad, "at": ["{:.6f}, {:.6f}".format(*to_ll(x, y))
                                            for x, y in bad["xy"]]})
            continue
        paved = any(face_vertex_set(planar, planar.faces[f]) & surf.gs_vertices
                    for p in own for f, _r in p.faces)
        seat = _seat_of(surf, stations[gid], cells[gid], floors.get(gid), held, paved)
        if seat is None:
            continue
        z0, src, multi, nst = seat
        multi = [(c, z) for c, z in multi if c >= MULTI_MIN]
        kept = tuple((f, "landing") for p in own if p.how == "registered" and p.block in hp
                     for f, _r in p.faces)
        out.append(GroupSeat(
            int(gid), round(float(z0), 3), src, tuple(sorted(pids_of.get(gid, ()))),
            tuple(sorted((f, r, p.yk) for p in own if p.key not in hp
                         and not (p.how == "registered" and p.block in hp)
                         for f, r in p.faces)),
            tuple((int(c), round(float(z), 3)) for c, z in multi), int(nst),
            _feet(own), kept,
            _held_witnessed(own, hp)))
    return out


def _held_witnessed(own: _t.Sequence[_t.Any], hp: _t.Collection[str]
                    ) -> tuple[tuple[int, str], ...]:
    """``(face, ref)`` of the held pads (keys ``hp``) WITNESSED at their own
    level (R2: ``LEVEL_CELLS_MIN`` cells within ``LEVEL_DZ``) -- the held
    pads that enforce their group's seat (:class:`GroupSeat` ``held``)."""
    return tuple(sorted((f, r) for p in own if p.key in hp
                        and p.evidence >= LEVEL_CELLS_MIN for f, r in p.faces))


def _row_vertices(row: _t.Any) -> tuple[int, ...]:
    if hasattr(row, "terms"):
        return tuple(int(v) for v, _c in row.terms)
    if hasattr(row, "group"):
        return tuple(int(v) for v in row.group)
    if hasattr(row, "a"):
        return (int(row.a), int(row.b))
    return (int(row.v),)


def _apron_held(s: GroupSeat, yk: float, vs: _t.Iterable[int], const: _t.Container[int],
                levels: _t.Mapping[int, float], welds: _t.Mapping[int, list]
                ) -> tuple[bool, list[float]]:
    """``(the airside holds this face, |constant - z0 - y_k| on it)``: a
    stage-1 constant on the face standing more than :data:`FEET_M` off
    ``z0 + y_k`` (its flat rows die beside a pin, R3), or one welded to a
    vertex of it by a row allowing at most :data:`FEET_M` (``welds``:
    vertex -> [(constant, allowed dz)]) standing further off than the row
    allows by more than :data:`SAME_M` (the row outranks the pin) -- or, for
    a seat stage 2 places (:data:`FREE`), any such constant: the apron edge
    levels that face, not the group (23a)."""
    on = [float(levels[v]) for v in vs if v in const]
    weld = [(float(levels[c]), w) for v in vs for c, w in welds.get(v, ())]
    dev = [abs(z - s.z0 - yk) for z in on]
    if s.source in FREE:
        return bool(on or weld), dev
    return (any(d > FEET_M for d in dev)
            or any(abs(z - s.z0 - yk) - w > SAME_M for z, w in weld)), dev


def _pins(planar: PlanarMap, seats: _t.Sequence[GroupSeat], const: _t.Container[int],
          held: _t.Container[int], levels: _t.Mapping[int, float],
          soft: _t.Mapping[int, str] = _t.cast(_t.Mapping[int, str], {}),
          runout: _t.Container[str] = (),
          welds: _t.Mapping[int, list] = _t.cast(_t.Mapping[int, list], {}),
          held_v: _t.Container[int] = ()) -> tuple[dict, int, list[float], dict]:
    """``(vertex -> (its seat, y_k, ref), riser vertices, |constant - z0 -
    y_k|, gid -> [(face, why)] left unpinned)``.  A face is left to stage 2
    whole when it welds a stage-2 airside or a structure vertex (``soft``,
    :func:`_welded`), is a landing a road runs out to at its grade
    (``runout``), or the airside holds it (``"apron"``,
    :func:`_apron_held`: a pinned interior would fold the pad against it,
    23a).  A vertex two pads ask different levels of (pads of two groups:
    one group's are one level, ``group_pads``) is a RISER no pad here can
    stand on: both faces are left to today's rows (``"riser"``; B2 mints
    the riser strip) -- the count is of those vertices; so is a face meeting
    a level today's rows hold (:func:`_meets_today`)."""
    from ..model.planar import face_vertex_set
    dev: list[float] = []
    back: dict[int, list[tuple[int, str]]] = {}
    cand: list[tuple[GroupSeat, int, str, float, set]] = []
    kept = {v for s in seats for f, _w in s.kept
            for v in face_vertex_set(planar, planar.faces[f])}
    for s in seats:
        if s.kept:
            back.setdefault(s.gid, []).extend(s.kept)
        for fid, ref, yk in s.faces:
            vs = face_vertex_set(planar, planar.faces[fid])
            apron, off = _apron_held(s, yk, vs, const, levels, welds)
            dev.extend(off)
            why = ("runout" if ref in runout else
                   next((soft[v] for v in vs if v in soft), "apron" if apron else
                        "riser" if _meets_today(s, vs, kept, held_v) else None))
            if why:
                back.setdefault(s.gid, []).append((fid, why))
            else:
                cand.append((s, fid, ref, yk, {v for v in vs if v not in const
                                                and v not in held}))
    want: dict[int, list[tuple[GroupSeat, float, str]]] = {}
    for s, _f, ref, yk, vs in cand:
        for v in vs:
            want.setdefault(v, []).append((s, yk, ref))
    risers = {v for v, ts in want.items()
              if max(s.z0 + yk for s, yk, _r in ts) - min(s.z0 + yk for s, yk, _r in ts) > SAME_M}
    out: dict[int, tuple[GroupSeat, float, str]] = {}
    for s, fid, ref, yk, vs in cand:
        if vs & risers:
            back.setdefault(s.gid, []).append((fid, "riser"))
            continue
        for v in vs:
            out.setdefault(v, (s, yk, ref))
    return out, len(risers), dev, back


def _meets_today(s: GroupSeat, vs: _t.Collection[int], kept: _t.Container[int],
                 held_v: _t.Container[int]) -> bool:
    """A pad face meeting a level today's rows hold: a kept landing (its
    held block's datum column) or a held pad's face, unless its own seat is
    that held pad's zero (a group's pads sharing a vertex are one level,
    ``group_pads``).  Pinned, it would stand a riser against them (HECA:
    an airside-seated pad 0.8 m off its held block's landing)."""
    return any(v in kept or (v in held_v and s.source != "held") for v in vs)


def _welds(cs: _t.Any, const: _t.Container[int]) -> dict[int, list[tuple[int, float]]]:
    """``vertex -> [(stage-1 constant, allowed dz)]``: the grade rows
    (``Diff``) holding a stage-2 vertex within :data:`FEET_M` of a
    constant -- a pad rim welded to the apron edge beside it."""
    out: dict[int, list[tuple[int, float]]] = {}
    for r in cs.diffs:
        w = float(r.cap) * float(r.d)
        a, b = int(r.a), int(r.b)
        if w <= FEET_M and (a in const) != (b in const):
            v, c = (b, a) if a in const else (a, b)
            out.setdefault(v, []).append((c, w))
    return out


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
    held_v = ({v for f in _held(planar, law, levels)
               for v in face_vertex_set(planar, planar.faces[f])}
              if getattr(planar.registries, "held", None) else set())
    at, riser, dev, back = _pins(planar, seats, const, keep_out, levels, soft, runout,
                                 _welds(cs, const), held_v)
    pins = {v: s.z0 + yk for v, (s, yk, _r) in at.items() if s.source not in FREE}
    heads = _pad_heads(law)

    def _live(row: _t.Any) -> bool:
        # R3: a pad-head row over this module's vertices only (and, beside a
        # pin, stage 1's constants) is dead -- the pins and ties name it
        if row.source.ruling.split(" (")[0].strip() not in heads:
            return True
        vs = _row_vertices(row)
        if not any(v in at for v in vs):
            return True
        pinned = any(v in pins for v in vs)
        return not all(v in at or (pinned and v in const) for v in vs)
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
                     for k in ("apron", "plateau", "structure", "runout", "landing",
                               "riser")},
        "datums": datums, "back": back,
        "enforced": frozenset(s.gid for s, _y, _r in at.values())
        | frozenset(s.gid for s in seats if s.held)}


def _pad_heads(law: Law) -> frozenset[str]:
    """R3: the pad tier of ``[design] hard_conflict_ranks`` and the pad's
    own flatness head (``pads.FLAT_RULING``)."""
    from ..law.tables import design
    from .pads import FLAT_RULING
    d = design(law)
    tiers = list(d.hard_conflict_tiers)
    tier = d.hard_conflict_ranks[tiers.index("pad")] if "pad" in tiers else ()
    return frozenset((*tier, FLAT_RULING))


def group_seat_rewrite(planar: PlanarMap, law: Law, airport: _t.Any, cs: _t.Any,
                       levels: _t.Mapping[int, float],
                       free: _t.Collection[int] = ()) -> "tuple[_t.Any, dict]":
    """BETWEEN THE STAGES: every group seated (:func:`seat_groups`) and its
    pads pinned (:func:`pin_pads`).  The report carries the seats the patch
    enforced (``seats``, :func:`published`'s input), the others
    (``unenforced``, report-only, R5), the seat conflicts (R6) and the
    counts."""
    rep: dict[str, _t.Any] = {}
    seats = seat_groups(planar, law, airport, levels, rep)
    rep.update(seats=(), unenforced=(), groups=len(seats))
    if not seats:
        return cs, rep
    cs, counts = pin_pads(planar, law, seats, cs, levels, free)
    datums, back = counts.pop("datums"), counts.pop("back")
    enforced = counts.pop("enforced")
    recs = [{**_record(s), **({"datum": list(datums[s.gid])} if s.gid in datums else {}),
             **({"unpinned": [[f, w] for f, w in back[s.gid]]} if s.gid in back else {})}
            for s in seats]
    rep["seats"] = tuple(r for r in recs if r["gid"] in enforced)
    rep["unenforced"] = tuple({k: r[k] for k in ("gid", "z0", "source")}
                              for r in recs if r["gid"] not in enforced)
    rep.update(counts,
               by_source={k: sum(1 for s in seats if s.source == k and s.gid in enforced)
                          for k in ("held", "airside", "groundside", "ground")},
               faces=sum(len(s.faces) for s in seats),
               multi=sum(1 for s in seats if s.multi),
               feet=[sum(s.feet[0] for s in seats), sum(s.feet[1] for s in seats)])
    return cs, rep


def log_line(icao: str, rep: _t.Mapping[str, _t.Any]) -> str:
    """The say-lines of the rewrite's report: the counts, then one line per
    seat conflict (R6: both zeros, the gap, their cells, where)."""
    keep = {k: (len(v) if k in ("unenforced", "conflicts") else v) for k, v in rep.items()
            if k != "seats"}
    out = [f"[{icao}] group seats (RULINGS 2026-12-04a/b): {keep}"]
    out.extend(f"[{icao}]   WARNING: {w}" for w in warnings_of(rep))
    return "\n".join(out)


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
