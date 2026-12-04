"""THE FOOTPRINT VIEW: the airport's objects seen from underneath, and the
groups they form (owner RULINGS 2026-12-02a; spec
``findings/grouping-20261202/SPEC-grouping.md`` V0-V2, stage 1).

The owner, verbatim: "look at the whole airport plan in 2D from underneath on
a flat plane and consider all objects that are connected by something other
than a fence or hedge, those would be the groups".  Read ONCE, at load, over
the load partition's units (``pack_partition.partition_pack``) and cached
with it; the rebake plan carries ``part id -> group id`` to the object stage.
Stage 2: the object stage's unit relation (:func:`plan_groups`).

V0 THE OUTLINES: every part's plan outline in ONE local metre frame about the
parts' mean (``geom/deg_metres.m_per_deg_exact``) -- its ``Part.rings`` (drawn
where X-Plane draws them: the #2356 metre scale is the partition's), else its
plan box; a box of no area is grown by ``contact.OUTLINE_SIMPLIFY_M``.

V1 THE CLASSES, each by a law in force:

* FREE LINE (fence, hedge, free-standing or compound wall; 12-01g, 14a (2),
  12-02a (3)): ``free_line.free_line_pids`` per unit, and a CLOSED WALL RING
  (``free_line.closed_wall_rings``) -- read only where the caller can open
  the files (:func:`shaped_by`).  A free line is no node and no link; its
  group id is :data:`FREE`.
  A free line in STACKED CONTACT (a piece standing on its top, or it on
  another's, one authored frame: ``stacked_contact``, #2377) joins that
  piece's group, and links nothing else.
* GROUND SHEET (#2074, 12-02a (1)): a part neither solid nor free whose
  height is at most ``[placement] isolated_sheet_max_aspect`` of its plan
  diagonal -- links nothing.
* SOLID (``free_line.FreeLaw.solid``): ``chain_min_height_m`` tall, or
  standing over ``elevated_base_m`` (a roof, a deck, a bridge).
* THIN PIECE: the rest.
* GROUND (a terrain model the pack reading recognised: a shell, a relief
  skin, bridged ground): not in the view at all.

V2 THE LINKS (12-02a (2)):

* L1 two nodes (neither a free line nor a ground sheet) with no visible gap,
  ``[placement] touch_gap_m``, are one object;
* L2 two SOLIDS within ``open_frame_seat.TOUCH_M`` are one group (22o, 16k);
* L3 a ground sheet, or a thin piece alone in its group, at least
  ``[placement] contents_min_fraction`` inside a group's outline grown by
  ``TOUCH_M`` is that group's CONTENTS (09-18r) and links nothing.  A host
  is a group of two or more nodes, or of one solid.

A group's id is the ``pid`` of its first part in partition order."""
from __future__ import annotations

import dataclasses as _dc
import time
import typing as _t

import numpy as np

__all__ = ["FREE", "SOLID", "THIN", "SHEET", "LINE", "view",
           "shaped_by", "log_line", "ROOT", "group_root", "plan_groups", "group_seats",
           "cut_groups", "cut_view"]

#: the group id of a free line: no group
FREE = -1

#: the prefix of a group's ROOT as the object stage spells it (stage 2): the
#: seat passes key their one zero per (root, frame) share
#: (``open_frame_seat.group_key``) and every reason that names a group reads
#: ``fu:`` (``touch_graph``, ``deck_profile``), so a group is ``fu:g<gid>``
ROOT = "fu:g"

#: class codes, one per part (:attr:`FootprintView.kind`)
SOLID, THIN, SHEET, LINE = 0, 1, 2, 3


@_dc.dataclass(frozen=True, eq=False)
class FootprintView:
    """One airport's footprint view: per part read, in partition order, its
    ``pid``, its group id (:data:`FREE` for a free line), its class code,
    whether it is a closed wall ring and whether it is contents."""

    pids: np.ndarray
    gids: np.ndarray
    kind: np.ndarray
    ring: np.ndarray
    contents: np.ndarray
    #: parts of the GROUND class left out of the view
    ground: int = 0
    seconds: float = 0.0
    #: THE LINKS (stage 4): ``(k, 2)`` part-id pairs, the L1/L2 links that
    #: joined two components -- a spanning subset of each group, the
    #: partition's contact relation (``pack_partition``); ``None`` on a view
    #: read before stage 4
    links: "np.ndarray | None" = None

    def contacts(self) -> tuple[tuple[int, int], ...]:
        """The links as sorted ``(low pid, high pid)`` pairs."""
        if self.links is None or not len(self.links):
            return ()
        lk = np.sort(np.asarray(self.links, dtype=np.int64), axis=1)
        return tuple(sorted({(int(a), int(b)) for a, b in lk.tolist()}))

    def group_of(self, pids: "_t.Collection[int] | None" = None) -> dict[int, int]:
        """``pid -> group id`` over the view, or over ``pids`` only."""
        if pids is None:
            return dict(zip(self.pids.tolist(), self.gids.tolist(), strict=False))
        keep = np.isin(self.pids, np.fromiter(pids, dtype=np.int64))
        return dict(zip(self.pids[keep].tolist(), self.gids[keep].tolist(), strict=False))

    def counts(self) -> dict[str, int]:
        """The classes and the groups, counted."""
        _ids, n = np.unique(self.gids[self.gids != FREE], return_counts=True)
        return {"parts": int(len(self.pids)), "groups": int(len(n)),
                "multi": int((n > 1).sum()), "largest": int(n.max()) if len(n) else 0,
                "solid": int((self.kind == SOLID).sum()),
                "thin": int((self.kind == THIN).sum()),
                "sheets": int((self.kind == SHEET).sum()),
                "free_lines": int((self.kind == LINE).sum()),
                "wall_rings": int(self.ring.sum()),
                "contents": int(self.contents.sum()), "ground": int(self.ground)}


@_dc.dataclass(frozen=True)
class _Rules:
    """The numbers the view reads, each where it lives (module doc)."""

    touch_gap_m: float
    reach_m: float
    contents_min_fraction: float
    sheet_max_aspect: float
    grow_m: float


def _rules(law: _t.Any) -> _Rules:
    from .contact import OUTLINE_SIMPLIFY_M
    from .open_frame_seat import TOUCH_M
    pl = law.tables.structures.placement
    return _Rules(float(pl.touch_gap_m), float(TOUCH_M), float(pl.contents_min_fraction),
                  float(pl.isolated_sheet_max_aspect), float(OUTLINE_SIMPLIFY_M))


def _outlines(parts: _t.Sequence[_t.Any], grow_m: float) -> tuple[np.ndarray, dict]:
    """V0: every part's plan outline in one local metre frame (module doc),
    and each ringed part's ring polygons (``part index -> [polygon]``)."""
    import shapely

    from ..geom.deg_metres import m_per_deg_exact
    la0 = float(np.mean([p.lat for p in parts]))
    lo0 = float(np.mean([p.lon for p in parts]))
    mlat, mlon = m_per_deg_exact(la0)
    out = np.empty(len(parts), dtype=object)
    coords, owner = [], []
    for i, p in enumerate(parts):
        for r in getattr(p, "rings", ()) or ():
            if len(r) >= 3:
                a = np.asarray(r, dtype=float)
                coords.append(np.vstack((a, a[:1])))     # closed, as a Polygon closes it
                owner.append(i)
    polys = np.empty(0, dtype=object)
    if coords:
        lens = np.fromiter((len(c) for c in coords), dtype=np.int64, count=len(coords))
        ll = np.concatenate(coords)
        xy = np.column_stack(((ll[:, 1] - lo0) * mlon, (ll[:, 0] - la0) * mlat))
        polys = shapely.polygons(shapely.linearrings(
            xy, indices=np.repeat(np.arange(len(coords)), lens)))
        bad = ~shapely.is_valid(polys)
        if bad.any():
            polys[bad] = shapely.buffer(polys[bad], 0.0)
    by: dict[int, list] = {}
    for g, i in zip(polys, owner, strict=False):
        if not g.is_empty:
            by.setdefault(i, []).append(g)
    for i, gs in by.items():
        out[i] = gs[0] if len(gs) == 1 else shapely.union_all(gs)
    rest = [i for i in range(len(parts)) if out[i] is None]
    if rest:
        b = np.array([parts[i].box for i in rest], dtype=float)
        boxes = shapely.box((b[:, 1] - lo0) * mlon, (b[:, 0] - la0) * mlat,
                            (b[:, 3] - lo0) * mlon, (b[:, 2] - la0) * mlat)
        flat = shapely.area(boxes) == 0.0
        if flat.any():
            boxes[flat] = shapely.buffer(boxes[flat], grow_m)
        out[np.asarray(rest)] = boxes
    return out, by


def shaped_by(cache: _t.Any, law: _t.Any) -> _t.Callable[[_t.Any, _t.Any], bool]:
    """``(member, part) -> bool``: are the part's own triangles line-shaped
    (``line_object.is_line_shaped``), read through the ``obj8.ResourceCache``
    ``cache`` from the member's authored file.  A file it cannot read says
    no."""
    from . import line_object as _lo
    line = _lo.line_law(law)

    def shaped(m: _t.Any, p: _t.Any) -> bool:
        geom = cache.geometry(m.authored_path)
        comps = cache.components(m.authored_path) if geom is not None else ()
        return (0 <= int(p.comp) < len(comps)
                and _lo.is_line_shaped(geom, comps[int(p.comp)], line))
    return shaped


def _components(n: int, edges: np.ndarray) -> np.ndarray:
    """Each index's component, named by its smallest member."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    if not len(edges):
        return np.arange(n)
    m = coo_matrix((np.ones(len(edges)), (edges[:, 0], edges[:, 1])), shape=(n, n))
    _k, lab = connected_components(m, directed=False)
    first = np.full(int(lab.max()) + 1, n, dtype=np.int64)
    np.minimum.at(first, lab, np.arange(n))
    return first[lab]


#: the first batch of candidate pairs :func:`_link` tests; each next one is
#: twice the last (a speed knob only: the components do not depend on it)
_BATCH = 4096


def _link(polys: np.ndarray, mask: np.ndarray, d: float,
          edges: list[np.ndarray]) -> np.ndarray:
    """Add to ``edges`` the pairs of ``mask``'s outlines within ``d`` that
    join two components, and return the components.  The candidates are the
    pairs whose boxes grown by ``d`` meet; a pair already in one component
    is never tested -- which changes no component, and spares the dense
    terminal its hundreds of thousands of exact distances."""
    import shapely
    n = len(polys)
    root = _components(n, np.vstack(edges))
    idx = np.nonzero(mask)[0]
    if len(idx) < 2:
        return root
    b = shapely.bounds(polys[idx])
    a, c = shapely.STRtree(polys[idx]).query(
        shapely.box(b[:, 0] - d, b[:, 1] - d, b[:, 2] + d, b[:, 3] + d))
    k = a < c
    a, c = idx[a[k]], idx[c[k]]
    at, step = 0, _BATCH
    while at < len(a):
        pa, pc = a[at:at + step], c[at:at + step]
        at += step
        step *= 2
        live = root[pa] != root[pc]
        pa, pc = pa[live], pc[live]
        ok = shapely.dwithin(polys[pa], polys[pc], d)
        if ok.any():
            edges.append(np.column_stack((pa[ok], pc[ok])))
            root = _components(n, np.vstack(edges))
    return root


def _contents(polys, root: np.ndarray, lone: np.ndarray, host: np.ndarray,
              reach_m: float, frac: float) -> dict[int, int]:
    """L3: ``lone index -> host root`` for each lone piece at least ``frac``
    inside a host group's outline grown by ``reach_m``.  Only the host parts
    within ``reach_m`` of the piece reach it, so only they are unioned."""
    import shapely
    cand = np.nonzero(lone)[0]
    hs = np.nonzero(host)[0]
    if not len(cand) or not len(hs):
        return {}
    ci, hi = shapely.STRtree(polys[hs]).query(polys[cand], predicate="dwithin",
                                              distance=reach_m)
    near: dict[int, dict[int, list]] = {}
    for c, h in zip(cand[ci].tolist(), hs[hi].tolist(), strict=False):
        near.setdefault(c, {}).setdefault(int(root[h]), []).append(polys[h])
    out: dict[int, int] = {}
    for c, groups in near.items():
        g = polys[c]
        ar = float(g.area)
        best, bf = -1, 0.0
        for k in sorted(groups):
            f = _inside(g, ar, groups[k], reach_m)
            if f > bf:
                best, bf = k, f
        if bf >= frac:
            out[c] = best
    return out


def _inside(g: _t.Any, ar: float, hs: list, reach_m: float) -> float:
    """The share of ``g`` (area ``ar``) within ``reach_m`` of the outlines
    ``hs``.  One outline covering it answers whole; otherwise only the hosts'
    ground within ``reach_m`` of ``g``'s box can reach ``g``, so the union is
    clipped to it first -- the same share, at a terminal's fraction of the
    cost."""
    import shapely
    if ar <= 0.0 or any(h.covers(g) for h in hs):
        return 1.0
    x0, y0, x1, y1 = g.bounds
    near = np.asarray(hs, dtype=object)
    try:
        near = shapely.clip_by_rect(near, x0 - reach_m, y0 - reach_m,
                                    x1 + reach_m, y1 + reach_m)
    except shapely.errors.GEOSException:       # a degenerate clip: read them whole
        pass
    return float(g.intersection(shapely.union_all(near).buffer(reach_m)).area) / ar


def _parts_of(units, ground: set) -> tuple[list, list, int]:
    """The view's parts (the GROUND class left out), the member of each,
    and how many were left out."""
    parts, owners, n_ground = [], [], 0
    for u in units:
        for m in u.members:
            if m.id in ground:
                n_ground += len(m.parts)
            else:
                parts.extend(m.parts)
                owners.extend([m] * len(m.parts))
    return parts, owners, n_ground


def _free_lines(units, ground: set, rings: dict, at: dict, reach_m: float) -> set:
    """``free_line.free_line_pids`` per unit, read over the view's own ring
    polygons (``at``: pid -> part index)."""
    from .free_line import free_line_pids

    def outlines(p: _t.Any) -> list:
        return rings.get(at[p.pid], [])
    out: set = set()
    for u in units:
        kept = tuple(m for m in u.members if m.id not in ground)
        if kept:
            out |= free_line_pids(_dc.replace(u, members=kept)
                                  if len(kept) < len(u.members) else u, reach_m, outlines)
    return out


def view(units: _t.Sequence[_t.Any], law: _t.Any, ground: _t.Collection[str] = (),
         shaped: "_t.Callable[[_t.Any, _t.Any], bool] | None" = None) -> FootprintView:
    """THE VIEW of ``units`` (``model.rebake.Unit``: members of parts) under
    ``law``; ``ground`` the member ids of the GROUND class, ``shaped`` the
    triangles' line verdict (:func:`shaped_by`; ``None`` reads no closed
    wall ring) (module doc)."""
    import shapely

    from .free_line import closed_wall_rings, free_law
    t0 = time.perf_counter()
    rules = _rules(law)
    flaw = free_law()
    gset = set(ground)
    parts, owners, n_ground = _parts_of(units, gset)
    n = len(parts)
    pids = np.fromiter((p.pid for p in parts), dtype=np.int64, count=n)
    if not n:
        z = np.zeros(0, dtype=bool)
        return FootprintView(pids, pids.copy(), np.zeros(0, dtype=np.int8), z, z,
                             n_ground, time.perf_counter() - t0,
                             np.zeros((0, 2), dtype=np.int64))
    polys, rings = _outlines(parts, rules.grow_m)
    free_ids = _free_lines(units, gset, rings, {int(q): i for i, q in enumerate(pids)},
                           rules.reach_m)
    free = np.fromiter((p.pid in free_ids for p in parts), dtype=bool, count=n)
    solid = np.fromiter((flaw.solid(p) for p in parts), dtype=bool, count=n) & ~free
    b = shapely.bounds(polys)
    diag = np.hypot(b[:, 2] - b[:, 0], b[:, 3] - b[:, 1])
    h = np.fromiter((float(getattr(p, "height_m", 0.0) or 0.0) for p in parts),
                    dtype=float, count=n)
    sheet = ~solid & ~free & (h <= rules.sheet_max_aspect * diag)
    ring = closed_wall_rings(parts, owners, polys, ~free & ~sheet, solid, flaw,
                             rules.reach_m, shaped)
    free |= ring
    solid &= ~ring
    leaf = ~solid & ~free
    node = ~free & ~sheet
    edges = [np.zeros((0, 2), dtype=np.int64)]
    _link(polys, node, rules.touch_gap_m, edges)
    root = _link(polys, solid, rules.reach_m, edges)
    size = np.bincount(root[node], minlength=n)
    lone = ~free & (sheet | (leaf & (size[root] == 1)))
    host = node & ~lone & ((size[root] > 1) | solid[root])
    contents = np.zeros(n, dtype=bool)
    for i, k in _contents(polys, root, lone, host, rules.reach_m,
                          rules.contents_min_fraction).items():
        root[i] = k
        contents[i] = True
    gids = pids[root]
    gids[free] = FREE
    # #2377 (owner 2026-12-03): a free line in STACKED CONTACT -- a roof on
    # its top, or it on another piece's -- joins THAT piece's group
    from .stacked_contact import stacked
    frame_of = {m.id: str(u.id) for u in units for m in u.members}
    on = stacked(parts, [frame_of.get(m.id, "") for m in owners], polys, free,
                 node, rules.touch_gap_m)
    take = np.nonzero(on >= 0)[0]
    if len(take):
        gids[take] = gids[on[take]]
        free[take] = False
        ring[take] = False
        solid[take] = np.fromiter((flaw.solid(parts[i]) for i in take), dtype=bool,
                                  count=len(take))
    kind = np.full(n, THIN, dtype=np.int8)
    kind[solid] = SOLID
    kind[sheet] = SHEET
    kind[free] = LINE
    return FootprintView(pids, gids, kind, ring, contents, n_ground,
                         time.perf_counter() - t0, pids[np.vstack(edges)])


def log_line(icao: str, v: "FootprintView | None") -> str:
    """The ONE ``[groups]`` line per airport."""
    if v is None:
        return f"[groups] {icao}: no footprint view (a partition read without one)"
    c = v.counts()
    return (f"[groups] {icao}: {c['groups']} group(s) ({c['multi']} of 2+ parts, "
            f"largest {c['largest']}) over {c['parts']} part(s): {c['solid']} solid, "
            f"{c['thin']} thin, {c['sheets']} ground sheet(s), {c['free_lines']} free "
            f"line(s) ({c['wall_rings']} closed wall ring(s)), {c['contents']} contents; "
            f"{c['ground']} ground part(s) left out; {v.seconds:.2f} s")


def group_root(gid: int) -> str:
    """The root the object stage spells group ``gid`` as (:data:`ROOT`)."""
    return f"{ROOT}{int(gid)}"


def plan_groups(plan: _t.Any, law: _t.Any = None) -> dict[int, int]:
    """``part id -> group id`` of a rebake plan: the groups the load read
    (``RebakePlan.footprint_groups``, or a ``PackPartition``'s own
    ``footprint``); a plan written before stage 1 is
    read here once (the files opened for its closed wall rings, its
    terrain models left in).  A free line maps to :data:`FREE`."""
    got = getattr(plan, "footprint_groups", ()) or ()
    if got:
        return {int(p): int(g) for p, g in got}
    v = getattr(plan, "footprint", None)       # the load partition's own view
    if v is not None:
        return v.group_of()
    from . import frame_entry as _fe
    from .obj8 import ResourceCache
    if law is None:
        from ..law import Law
        law = Law.load()
    cache = ResourceCache(law.tables.structures.basin.min_solid_thickness_m, _fe.quantum(law))
    return view(plan.units, law, shaped=shaped_by(cache, law)).group_of()


def cut_groups(plan: _t.Any, groups: _t.Mapping[int, int],
               cut: _t.Collection[int], touch_m: float,
               own: _t.Sequence[_t.Collection[int]] = ()) -> dict[int, int]:
    """V3 (owner RULINGS 2026-12-02a): a ``footprint_connector`` CUT verdict
    parts its group AT the connector.  Each group holding a cut part is
    re-read without it: its other parts' components over the plan's contacts
    (the view's links) and every pair of their plan boxes within ``touch_m``
    -- the links are a spanning subset, so a pair joined only through the
    connector is read again by its boxes.  The cut parts leave the map (the
    connector seats at its own low end); a group with no cut part is
    unchanged.  ``own`` (the object stage, #2381): each listed connector's
    cut parts are instead a group of their OWN, named so what rides the
    deck is known; the object stage gives that group no zero
    (``open_frame_seat.group_zero``)."""
    cut = set(cut)
    hit = {g for p, g in groups.items() if p in cut and g != FREE}
    out = {p: g for p, g in groups.items() if p not in cut and g not in hit}
    if not hit:
        return out
    import shapely
    box = {p.pid: p.box for u in plan.units for m in u.members for p in m.parts}
    rest = [p for p, g in groups.items() if g in hit and p not in cut and p in box]
    at = {p: i for i, p in enumerate(rest)}
    lk = [(at[a], at[b]) for a, b in getattr(plan, "contacts", ()) if a in at and b in at]
    b = np.asarray([box[p] for p in rest], dtype=float).reshape(-1, 4)
    dla = touch_m / 111_132.0
    dlo = dla / np.maximum(np.cos(np.radians(b[:, 0])), 1e-6)
    grown = shapely.box(b[:, 1] - dlo, b[:, 0] - dla, b[:, 3] + dlo, b[:, 2] + dla)
    i, j = shapely.STRtree(grown).query(grown, predicate="intersects")
    same = np.fromiter((groups[rest[x]] == groups[rest[y]] for x, y in zip(i, j)),
                       dtype=bool, count=len(i))
    k = (i < j) & same
    edges = np.vstack([np.asarray(lk, dtype=np.int64).reshape(-1, 2),
                       np.column_stack((i[k], j[k])).astype(np.int64)])
    root = _components(len(rest), edges)
    base = max(groups.values(), default=0) + 1
    for p, r in zip(rest, root.tolist()):
        out[p] = base + int(r)
    base = max(out.values(), default=base) + 1
    for k, pids in enumerate(own):
        out.update((p, base + k) for p in pids if p in cut and groups.get(p, FREE) != FREE)
    return out


def group_seats(groups: _t.Mapping[int, int], plan_wide: _t.Mapping[int, tuple]
                ) -> dict[int, tuple]:
    """THE UNIT RELATION of the object stage's seat passes (stage 2):
    ``part id -> (group root, its plan-wide zero, ...)`` -- ``plan_wide``'s
    seat (``footprint_seats.plan_wide_seats``) with its §16g unit replaced
    by the part's group (:func:`group_root`); a part with no plan-wide seat
    carries ``None`` for its zero (it names its group, votes no zero).  A
    free line is in no group and not in the map."""
    out: dict[int, tuple] = {}
    for pid, gid in groups.items():
        if gid == FREE:
            continue
        seat = plan_wide.get(pid)
        out[pid] = (group_root(gid),) + (tuple(seat[1:]) if seat else (None,))
    return out


def cut_view(plan: _t.Any, groups: _t.Mapping[int, int], span_m: float, touch_m: float,
             counts: "dict | None" = None) -> "tuple[dict[int, int], frozenset[str]]":
    """THE OBJECT STAGE'S GROUPS: ``groups`` (:func:`plan_groups`) with each
    CUT connector (``footprint_connector``'s stamped verdict, RULINGS
    2026-12-02a V3; a long thin connector of 2026-12-04c/g with the rest of
    its member, ``connector_track.track_parts``) parted out as a
    group of its own (:func:`cut_groups`), and those groups' roots (they and
    what their files carry take no group zero,
    ``open_frame_seat.group_zero``); unchanged with none.  The rigidity
    census reads the groups here too (``tools/seat_feet_census.py``)."""
    from . import footprint_connector as _fcv
    got = _fcv.verdicts_of(plan) if span_m > 0.0 else None
    cut = [v for v in got or () if not v.solid]
    if not cut or touch_m <= 0.0:
        return dict(groups), frozenset()
    if counts is not None:
        counts["view_connectors_cut"] = len(cut)
    # 12-04c (1) / 12-04g: a cut long thin connector parts out with its
    # supports (``connector_track``)
    from .connector_track import track_parts
    own = track_parts(plan, cut, groups)
    pids = frozenset().union(*own)
    out = cut_groups(plan, groups, pids, touch_m, own=own)
    return out, frozenset(group_root(out[p]) for p in pids if p in out)
