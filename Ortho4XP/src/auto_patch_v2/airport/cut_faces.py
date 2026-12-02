"""THE FACES A PACK DRAWS ALONG THE EDGE OF A CUT (#2356; spec
``wall-cut-20261201.md`` section 3, owner RULINGS 2026-12-01b): the wall
reader.  The cut's outline is walked station by station; a vertical plane
square to it cuts the pack's solids, and the station's WALL is read off that
section:

* a COLUMN is a run of touching wall faces (``[walled_plate]
  wall_normal_y_max``); it is the cut's when it covers the MIDDLE of the drop
  there (its foot at or under it, its top at or over it);
* the INSIDE FACE is the outermost column DRAWN toward the cut (OBJ8 draws
  one side of a triangle); where that column is drawn from both sides and a
  cap joins it to the next one in, that one (a box wall drawn double-sided);
* the OUTSIDE is where what joins that column above the middle of the drop
  meets the outside ground's level: the outer face there, else the next face
  out where it is drawn outward (the other skin of one wall, :func:`_skin`),
  else the cap's outside edge.  Solids thicker than ``[tunnel.object]
  wall_face_max_thickness_m`` are a building or a slab: no outside (a door,
  a facade).

Nothing here names a pack, a resource or an airport.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import typing as _t

import numpy as np
import shapely
from shapely.strtree import STRtree

from ..model.frame import XY
from . import obj8 as _obj8

__all__ = ["FaceHit", "cut_triangles", "read_outline"]

#: two drawn edges this close are one edge (OBJ text precision, T-cracks)
TOUCH_M = 0.01


@_dc.dataclass(frozen=True)
class FaceHit:
    """One station's wall: ``t`` its place along the outline, ``edge`` the
    outline edge it stands on; plan points: ``foot`` (the inside face's foot),
    ``outside`` (the object's outside at the ground's level; the foot where
    it has none); ``lean_m`` how far back of its foot the face stands at the
    ground's level; ``tangent`` the face's own plan direction; ``span`` the
    plan points of the face's triangles there; ``uncovered_m`` how far the
    wall's top stops under the ground; ``anchor`` where its object is placed;
    ``cap`` ``(x, y, z)`` the wall's outer top edge."""

    t: float
    edge: int
    foot: XY
    outside: XY
    lean_m: float
    tangent: XY
    span: tuple[XY, ...]
    foot_z: float
    uncovered_m: float
    anchor: XY | None = None
    cap: tuple[float, float, float] | None = None


class _CutTriangles:
    """Placed solid triangles ``(m, 3, 3)`` (east, north, z), indexed in
    plan; ``anchors`` ``(m, 2)`` where each one's object is placed."""

    def __init__(self, tris: np.ndarray, wall_normal_max: float,
                 anchors: np.ndarray | None = None):
        self.tris, self.anchors = tris, anchors
        n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        size = np.linalg.norm(n, axis=1)
        size[size == 0.0] = 1.0
        # OBJ8 draws the side its vertices run CLOCKWISE on; the placement
        # (x east, z south) keeps the handedness
        self.front = -n / size[:, None]
        self.wall = np.abs(self.front[:, 2]) < wall_normal_max
        #: plan metres a wall face may lean per metre of height
        self.lean_max = wall_normal_max / math.sqrt(1.0 - wall_normal_max ** 2)
        lo, hi = tris[:, :, :2].min(axis=1), tris[:, :, :2].max(axis=1)
        self.low = tris[:, :, 2].min(axis=1)
        self.tree = STRtree(shapely.box(lo[:, 0], lo[:, 1], hi[:, 0], hi[:, 1]))

    def __len__(self) -> int:
        return len(self.tris)

    def section(self, o, d, s0: float, s1: float, top: float) -> "_Section":
        """The solids cut by the vertical plane through ``o`` along the unit
        ``d``, between ``s0`` and ``s1`` and reaching under ``top``."""
        o, d = np.asarray(o, float), np.asarray(d, float)
        near = np.sort(self.tree.query(shapely.linestrings([o + d * s0, o + d * s1])))
        near = near[self.low[near] <= top]
        rel = self.tris[near][:, :, :2] - o
        side, s = rel @ np.array([-d[1], d[0]]), rel @ d
        z = self.tris[near][:, :, 2]
        hit = np.flatnonzero((side.min(axis=1) <= 0.0) & (side.max(axis=1) > 0.0))
        segs = np.empty((len(hit), 2, 2))
        for k, i in enumerate(hit):
            ends = []
            for p, q in ((0, 1), (1, 2), (2, 0)):
                u, v = side[i, p], side[i, q]
                if (u <= 0.0) != (v <= 0.0):
                    f = u / (u - v)
                    ends.append((s[i, p] + f * (s[i, q] - s[i, p]),
                                 z[i, p] + f * (z[i, q] - z[i, p])))
            segs[k] = ends if ends[0][1] <= ends[1][1] else ends[::-1]
        ids = near[hit]
        out = self.front[ids] @ np.array([d[0], d[1], 0.0])
        # a level of detail draws the same face again
        keys = np.column_stack([np.round(segs.reshape(-1, 4), 3), np.sign(np.round(out, 3)),
                                np.sign(np.round(self.front[ids, 2], 3))])
        k = np.sort(np.unique(keys, axis=0, return_index=True)[1]) if len(ids) else []
        return _Section(segs[k], ids[k], out[k], self.front[ids[k], 2], self.wall[ids[k]])


class _Section:
    """One section's drawn edges: ``segs`` ``(k, 2, 2)`` of ``(s, z)`` (low
    end first), their triangles, the outward and upward parts of the side
    each is drawn on, and which are wall faces."""

    def __init__(self, segs, ids, out, up, wall):
        self.segs, self.ids, self.out, self.up, self.wall = segs, ids, out, up, wall
        self._meets = None

    @property
    def meets(self) -> np.ndarray:
        """Which edges meet (an end of one on the other, :data:`TOUCH_M`)."""
        if self._meets is None:
            a, d = self.segs[:, 0], self.segs[:, 1] - self.segs[:, 0]
            n = np.maximum((d * d).sum(axis=1), 1e-18)
            hit = np.zeros((len(a), len(a)), bool)
            for e in (0, 1):
                rel = self.segs[:, None, e] - a[None]           # end of i off edge j
                f = np.clip((rel * d[None]).sum(axis=2) / n[None], 0.0, 1.0)
                hit |= np.hypot(*np.moveaxis(rel - f[:, :, None] * d[None], 2, 0)) <= TOUCH_M
            self._meets = hit | hit.T
        return self._meets

    def grown(self, start: _t.Iterable[int], pool: np.ndarray) -> np.ndarray:
        """The edges of ``pool`` (mask) that join the edges ``start``."""
        got = np.zeros(len(self.segs), bool)
        got[list(start)] = True
        while True:
            more = (self.meets[got].any(axis=0) & pool) | got
            if (more == got).all():
                return np.flatnonzero(got)
            got = more

    def columns(self) -> list[np.ndarray]:
        """The runs of meeting wall faces."""
        pool = self.wall & (self.segs[:, 1, 1] > self.segs[:, 0, 1])
        left, out = pool.copy(), []
        while left.any():
            col = self.grown([int(np.flatnonzero(left)[0])], pool)
            left[col] = False
            out.append(col)
        return out

    def at(self, edges, z: float) -> list[float]:
        """Where ``edges`` cross the level ``z``."""
        return [s0 + (z - z0) / (z1 - z0) * (s1 - s0)
                for (s0, z0), (s1, z1) in self.segs[edges].tolist()
                if z0 <= z <= z1 and z1 > z0]

    def stands_on_floor(self, foot) -> bool:
        """Does a floor drawn upward run from the cut to the face's ``foot``?"""
        for (a, b), up, wall in zip(self.segs.tolist(), self.up, self.wall, strict=True):
            lo, hi = sorted((a, b))
            if not wall and up > 0.0 and lo[0] < foot[0] - TOUCH_M <= hi[0]:
                f = min(1.0, (foot[0] - lo[0]) / (hi[0] - lo[0]))
                if abs(lo[1] + f * (hi[1] - lo[1]) - foot[1]) <= TOUCH_M:
                    return True
        return False


    def floor_runs_to(self, col, gap_m: float) -> bool:
        """Does a floor drawn upward run from the cut to the wall face ``col``
        (to it, under it or through it), ``gap_m`` short of it at most?"""
        for (a, b), up, wall in zip(self.segs.tolist(), self.up, self.wall, strict=True):
            lo, hi = sorted((a, b))
            if not wall and up > 0.0 and any(lo[0] < s <= hi[0] + gap_m for s in self.at(
                    col, min(max(hi[1], float(self.segs[col, 0, 1].min())),
                             float(self.segs[col, 1, 1].max())))):
                return True
        return False


def cut_triangles(objects: _t.Iterable, cache, law, near,
                  zeros: _t.Mapping[str, float] | None = None) -> _CutTriangles | None:
    """Every placement's solids within the plan geometry ``near``, placed;
    ``zeros`` the rendered zero of a placement the cut's own record seats."""
    x0, y0, x1, y1 = near.bounds
    out, at = [], []
    for o in objects:
        if not o.resolved or o.plan_bbox is None or not o.plan_bbox.intersects(near):
            continue
        g = cache.geometry(o.resolved)
        if g is None or not len(g.solid):
            continue
        a, b, d, e, xo, yo = _obj8.placement_affine(o.xy, o.heading_deg)
        v = g.vertices
        p = np.stack([a * v[:, 0] + b * v[:, 2] + xo, d * v[:, 0] + e * v[:, 2] + yo,
                      float((zeros or {}).get(str(o.id), o.base_z)) + v[:, 1]], axis=1)[g.solid]
        lo, hi = p.min(axis=1), p.max(axis=1)
        out.append(p[(lo[:, 0] <= x1) & (hi[:, 0] >= x0) & (lo[:, 1] <= y1) & (hi[:, 1] >= y0)])
        at.append(np.full((len(out[-1]), 2), o.xy, float))
    tris = np.concatenate(out) if out else np.zeros((0, 3, 3))
    return _CutTriangles(tris, float(law.tables.structures.walled_plate.wall_normal_y_max),
                         np.concatenate(at)) if len(tris) else None


def _read_face(tris: _CutTriangles, p, n, floor_z: float, ground_z: float, depth_m: float,
              reach_m: float, inside: bool = True, drawn_floor: bool = True,
              inside_m: float | None = None, own: tuple[float, float] | None = None):
    """The wall of the section through ``p`` along the outward unit ``n``, or
    ``None``: ``(s foot, s outside, lean, foot z, top z, triangles, cap)`` (the top
    its outside's, where it has one; the cap ``(s, z)`` the wall's outer top edge,
    whatever the ground, ``None`` of a solid), ``s`` along ``n``
    from ``p``.  Read from ``depth_m`` inside ``p`` to
    ``reach_m`` outside it; a solid thicker than ``depth_m`` has no outside.
    ``inside`` False: what stands inside ``p`` is no wall of the cut (``p``
    is the edge of the road in it).  ``drawn_floor``: the drop starts at the
    floor the object draws under the face (a ramp the cut's own floor does
    not follow); False where ``floor_z`` is the cut's own floor there.
    ``inside_m``: no wall of the cut stands further inside ``p`` (the cut's
    own floor runs on behind it).  ``own`` ``(off, gap)``: the cut's floor
    ends ``off`` inside ``p``; a face more than ``gap`` outside it that no drawn
    floor runs to is no wall of the cut, and its ``triangles`` are empty."""
    inside_m = depth_m if inside_m is None else inside_m
    # a wall face leans as far as a face still is one
    back = (ground_z - floor_z) * tris.lean_max
    inner = -depth_m - back - TOUCH_M
    sec = tris.section(p, n, inner, depth_m + back + reach_m, ground_z + depth_m)
    segs, columns, cols = sec.segs, sec.columns(), []
    for col in columns:
        # the drop it covers starts at the floor it stands on, where the
        # object draws one (a ramp the cut's own floor does not follow)
        foot = segs[col[int(np.argmin(segs[col, 0, 1]))], 0]
        low = min(max(floor_z, float(foot[1])), ground_z) \
            if drawn_floor and sec.stands_on_floor(foot) else floor_z
        mid = (low + ground_z) / 2.0
        at = sec.at(col, mid)
        crest = max(sec.at(col, float(segs[col, 1, 1].max())), default=inner)
        if at and float(foot[1]) <= mid and crest >= -inside_m - TOUCH_M and max(at) <= reach_m \
                and (inside or max(at) > TOUCH_M):
            here = col[(segs[col, 0, 1] <= mid) & (segs[col, 1, 1] >= mid)]
            cols.append((float(np.median(at)), col, sec.out[here], mid, foot))
    if not cols:
        return None
    # at the outline or inside it first, the outermost of them; a face
    # standing beyond the outline only where none does
    cols.sort(key=lambda c: -c[0])
    cols = [c for c in cols if c[0] <= TOUCH_M] or cols[::-1]
    k = next((i for i, c in enumerate(cols) if (c[2] < 0.0).any()), 0)
    while (k + 1 < len(cols) and (cols[k][2] > 0.0).any() and (cols[k + 1][2] < 0.0).any()
           and cols[k + 1][1][0] in sec.grown(cols[k][1], segs[:, 1, 1] >= cols[k][3])):
        k += 1
    _s, col, _out, mid, foot = cols[k]
    foot_s, foot_z = float(foot[0]), float(foot[1])
    if foot_z < floor_z - TOUCH_M:      # the face's foot is where the floor meets it
        foot_s = min(sec.at(col, floor_z), default=foot_s)
    top = float(segs[col, 1, 1].max())
    head, crest = (max(sec.at(col, q), default=foot_s) for q in (min(ground_z, top), top))
    got = sec.grown(col, segs[:, 1, 1] >= mid)
    under = got[segs[got, 0, 1] < ground_z - TOUCH_M]
    if top < ground_z - TOUCH_M and segs[under][:, :, 0].max() > crest + depth_m + TOUCH_M:
        return None             # a bank of the object's own rises behind it
    far, out_s, over = float(segs[got][:, :, 0].max()), foot_s, top
    if far - crest <= depth_m + TOUCH_M:
        outer = [s for c in columns if c is not col and np.isin(c, got).any()
                 for s in sec.at(c, ground_z)]
        if outer and max(outer) > head + TOUCH_M:
            out_s = max(outer)
            over = max(top, float(segs[got][:, :, 1].max()))
        else:
            out_s, skin = _skin(sec, [c for c in columns if not np.isin(c, got).any()], head,
                                mid, depth_m, max(far, foot_s))
            over = max(top, skin)
    # a column may hold a neighbour's face at a corner: the triangles of THIS
    # one are those that face the way its foot's does
    ids = sec.ids[col]
    ids = ids[[int(np.argmin(segs[col, 0, 1])), *range(len(ids))]]
    if own is not None and foot_s > own[1] - own[0] and not sec.floor_runs_to(col, own[1]):
        return foot_s, out_s, 0.0, foot_z, over, ids[:0], None
    flat = tris.front[ids][:, :2]
    along = flat[:, 0] * flat[0, 1] - flat[:, 1] * flat[0, 0]
    return (foot_s, out_s, max(head - foot_s, 0.0), foot_z, over,
            ids[np.abs(along) <= TOUCH_M],
            _cap(tris, p, n, (inner, depth_m + back + reach_m), sec.ids[col], mid, depth_m))


def _cap(tris: _CutTriangles, p, n, reach, face, mid: float, depth_m: float
         ) -> tuple[float, float] | None:
    """The outer top edge ``(s, z)`` of the wall whose inside face's triangles are
    ``face``: where all that joins them above ``mid`` ends, however high it stands
    (the DEM at a wall reads the cut's own side); ``None`` of a solid thicker,
    square to its face, than ``depth_m`` or with no outer skin."""
    sec = tris.section(p, n, *reach, math.inf)
    own = np.flatnonzero(np.isin(sec.ids, face))
    at = sec.at(own, mid)
    if not len(own) or not at:
        return None
    got = sec.grown(own, sec.segs[:, 1, 1] >= mid)
    inside, tall = min(at), sec.segs[own]
    far = max((s for c in sec.columns() if np.isin(c, got).any() and not np.isin(c, own).any()
               for s in sec.at(c, mid)), default=None)
    lean = math.atan2(abs(float(tall[:, 1, 0].max() - tall[:, 0, 0].min())),
                      float(tall[:, 1, 1].max() - tall[:, 0, 1].min()))
    if far is None or far <= inside + TOUCH_M \
            or (far - inside) * math.cos(lean) > depth_m + TOUCH_M:
        return None
    end = sec.segs[got].reshape(-1, 2)
    s = float(end[:, 0].max())
    return s, float(end[np.abs(end[:, 0] - s) <= TOUCH_M, 1].max())


def _skin(sec: _Section, columns, head: float, mid: float, depth_m: float, cap: float
          ) -> tuple[float, float]:
    """The outside of a wall whose outer face no drawn edge joins to its
    inner one (a box tunnel: the lining inside, the casing outside): the
    next of ``columns`` (none joins the wall) out that covers ``mid``, within
    ``depth_m``, when it is drawn outward alone; else ``cap``; and its top."""
    nxt = None
    for col in columns:
        at = sec.at(col, mid)
        if at and head + TOUCH_M < min(at) and (nxt is None or min(at) < nxt[0]):
            here = col[(sec.segs[col, 0, 1] <= mid) & (sec.segs[col, 1, 1] >= mid)]
            nxt = (min(at), bool((sec.out[here] > 0.0).all()), float(sec.segs[col, 1, 1].max()))
    return (max(nxt[0], cap), nxt[2]) if nxt and nxt[1] \
        and nxt[0] - head <= depth_m + TOUCH_M else (cap, -math.inf)


def _outline_stations(ring: _t.Sequence[XY], step_m: float):
    """``(edge, t, point, outward normal)`` along the closed ``ring``: the
    middles of equal runs of at most ``step_m`` on each edge."""
    pts = np.asarray(ring, float)
    if np.allclose(pts[0], pts[-1]):
        pts = pts[:-1]
    nxt = np.roll(pts, -1, axis=0)
    area = float(np.sum(pts[:, 0] * nxt[:, 1] - nxt[:, 0] * pts[:, 1]))
    t0 = 0.0
    for k, (a, b) in enumerate(zip(pts, nxt, strict=True)):
        d = b - a
        size = float(math.hypot(*d))
        if size > 0.0:
            u = d / size
            n = np.array([u[1], -u[0]]) * (1.0 if area > 0.0 else -1.0)
            m = max(1, int(math.ceil(size / step_m)))
            for i in range(m):
                w = (i + 0.5) * size / m
                yield k, t0 + w, a + u * w, n
        t0 += size


def read_outline(ring: _t.Sequence[XY], tris: _CutTriangles,
                 floor_at: _t.Callable[[float, float], float],
                 ground_at: _t.Callable[[float, float], float], step_m: float,
                 depth_m: float, reach_m: float, drawn_floor: bool = True, within: bool = False,
                 inside_m: float | None = None, own: tuple[float, float] | None = None,
                 wrong: list | None = None) -> list[FaceHit | None]:
    """The wall of every station of the cut's outline ``ring`` (module doc),
    ``None`` where no face covers the drop.  ``within``: the outline is the
    object's own edge, and no outside stands past it (a deck's slab runs on
    over the ground).  ``wrong`` is given the place of every face ``own``
    (:func:`_read_face`) says is no wall of the cut."""
    out: list[FaceHit | None] = []
    for edge, t, p, n in _outline_stations(ring, step_m):
        g = float(ground_at(*p))
        inside = p - n * TOUCH_M
        f = float(floor_at(*inside))
        got = None if math.isnan(g) or math.isnan(f) or g <= f else _read_face(
            tris, p, n, f, g, depth_m, reach_m, drawn_floor=drawn_floor, inside_m=inside_m,
            own=own)
        if got is not None and not len(got[5]):
            if wrong is not None:
                wrong.append(tuple(p + n * got[0]))
            got = None
        if got is None:
            out.append(None)
            continue
        foot_s, out_s, lean, foot_z, top, ids, cap = got
        if within:
            out_s = min(out_s, max(foot_s, 0.0))
        nrm = tris.front[ids[0]][:2]
        tang = np.array([-nrm[1], nrm[0]]) / max(float(math.hypot(*nrm)), 1e-12)
        along = np.array([-n[1], n[0]])
        if tang @ along < 0.0:
            tang = -tang
        out.append(FaceHit(t, edge, tuple(p + n * foot_s), tuple(p + n * out_s), lean,
                           tuple(tang), tuple(map(tuple, tris.tris[ids][:, :, :2].reshape(-1, 2))),
                           foot_z, max(0.0, g - top),
                           None if tris.anchors is None else tuple(tris.anchors[ids[0]]),
                           None if cap is None else (*(p + n * cap[0]), cap[1])))
    return out
