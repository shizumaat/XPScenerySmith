"""A PAD SLICED AT ITS GROUP'S FLAT UNDERSIDE LEVELS (owner RULINGS
2026-12-03e, 2026-12-04a (2)/(3), 2026-12-04f; spec
``one-seat-mechanism-20261204`` §6 B2).

Owner 2026-12-04T15:29Z / 15:31Z: "if we have the outline of the pad, we're
simply slicing it into several pads based on the underside we already read,
and each one is set at the flat elevation read from the underside map" / "The
slices should work like our new thin wall grading, pads anchor to their
"side" of the object. If there's zero width, probably leaving a 0.5 gap would
work but we want a near vertical step, inside the object so it's hidden by
the objects themselves."

THE PAD is today's outline: every flat piece of one pad key (its base ref; a
strip, collar or kerb is no pad).  ITS GROUP is the one most of the contact
cells over it belong to (``airport/underside_levels.group_contacts``); its
LEVELS are that group's flat underside levels over the pad
(``underside_levels.read_levels``).  A pad with one level is left whole.

THE SLICES.  On the arrangement's own lattice (``grid``: the identity
spacing, so every slice and riser edge is a grid line and survives the
snap), every cell within the map's own reach of a floor
(``underside_map.BEHIND_M``) takes the level of the nearest FLOORED contact
cell standing on a level (a wall's foot anchors nothing, 12-04a (3); where
two units' floors stack in plan the ground meets the lowest -- the upper one
rests on the lower unit, not on the ground); every other cell keeps the
pad's own level.  Each slice anchors to its own side of
the object and the line between two slices runs where the object's floor
changes level -- inside its footprint.  THE PAD'S OWN LEVEL is the one
most of the band within ``[design] pad_frontage_m`` of the airside reads --
the whole band takes it, so no riser ever ends on an airside ring (airside
is king: no airside vertex is made or moved) -- else the one the
groundside pavement it meets reads within that reach (the at-grade level
the roads and lots reach, 12-04b (2): a basement is a slice cut down to its
own y, never the pad's level) -- else the one most of the objects'
footprint stands on.  A belt two cells deep along every other pad, collar
or pavement the pad meets keeps the pad's level, so no slice meets a row it
cannot (its riser and one cell of the pad between); so does a rim
:data:`RIM_CELLS` cells deep along the pad's own outline, so every slice is a
hole in its piece and the outline -- and every airside weld and held
block's datum column on it -- is kept vertex for vertex.  Ground the pad has outside the objects'
footprint (its part seams closed, a courtyard left open) keeps the pad's
level: a slice is only ever under its objects, and every step is at an
object's edge.  A slice under :data:`~underside_levels.LEVEL_MIN_M2` joins
the neighbour it borders most (12-04a (3)).

THE RISER (12-04f (3)/(4)).  Between two slices the lower one gives up the
lattice cells it shares an edge or a corner with the higher one: a strip one
cell (``grid``, 0.5 m) wide, ``<slice>#strip`` -- the riser grammar of
``planar/low_level`` (a strip is skipped by every pad reader, takes no bank
row, and two rigid shapes either side of it are exempt from the step law,
``step_exemption_pad_to_pad``): the step is near-vertical, inside the object,
never graded as pavement.  The strip also takes the pad's part cells within
one cell of the slice (where the pad's outline cuts the lattice), so no other
piece of the pad touches a slice, even at a corner; no row spans two
(``constraints/riser``) and no frontage ramp reads one
(``constraints/frontage_ramp``).  The seat pins each slice at ``z0 + y``
(``constraints/group_pads`` reads its level here); a slice of a HELD pad the
seat does not pin -- its group seated by the object stage from its own feet
-- stands at the pad's level (``constraints/platform.landing_rows``: today's
surface); a registered level the slicer cut loses its old landing row.
(A census pair across a 0.5 m strip is still read by the cross-shape
proximity family: the instrument reads the riser as a pavement step.)

THE RECORDS.  The slice at the pad's own level keeps the pad's ref; every
other is ``<unit>/p<k>`` (``model.planar.plane_ref``, the
next free plane of the pad's unit: the object stage folds it into its unit,
``airport/placement_read``) and is registered in ``Registries.landings``
(``kind`` :data:`~model.slice_levels.UNDERSIDE_KIND`, ``block`` the pad, ``y``
its level less the pad's, ``y_feet`` its authored level).  Every slice's
authored level is in ``Registries.underside_levels`` -- the one reading the
seat pins ``z0 + y`` from (``model.slice_levels.levels_of``); no other level
source writes it.

Nothing here names a pack, an object or an airport.
"""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

import numpy as np
import shapely
from shapely.ops import unary_union

from ..airport.underside_levels import (
    LEVEL_MIN_M2,
    Contacts,
    group_contacts,
    level_labels,
    read_levels,
)
from ..geom.parts import nonempty_polygon_parts
from ..geom.underside_map import BEHIND_M
from ..geom.valid_area import minus, valid_area
from ..model.planar import STRIP_SUFFIX, level_pad_ref, plane_of, plane_origin_ref, plane_ref
from ..model.slice_levels import UNDERSIDE_KIND

__all__ = ["slice_pads"]

#: the least contact cells of one group over a pad that make it the group's
OWN_CELLS_MIN = 4
#: the pad's rim that keeps its level (:func:`_rim`): a slice cell's
#: centre this many cells in, its riser and its one-cell seal stay clear of
#: the outline
RIM_CELLS = 3
#: the 8-neighbourhood
_NB = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))


@_dc.dataclass
class _SliceGrid:
    """The lattice over one pad: origin ``(x0, y0)``, cell ``g``, a level
    index per cell (``lab``, ``[ix, iy]``) and which cells' centres are in
    the pad (``inside``)."""

    x0: float
    y0: float
    g: float
    lab: np.ndarray
    inside: np.ndarray

    @classmethod
    def over(cls, P: _t.Any, g: float) -> "_SliceGrid":
        x0, y0, x1, y1 = P.bounds
        x0, y0 = np.floor(x0 / g) * g - g, np.floor(y0 / g) * g - g
        nx, ny = int(np.ceil((x1 - x0) / g)) + 2, int(np.ceil((y1 - y0) / g)) + 2
        X, Y = np.meshgrid(x0 + (np.arange(nx) + 0.5) * g, y0 + (np.arange(ny) + 0.5) * g,
                           indexing="ij")
        return cls(float(x0), float(y0), float(g), np.full((nx, ny), -1, dtype=int),
                   shapely.contains_xy(P, X, Y))

    def seed(self, e: np.ndarray, n: np.ndarray, size: np.ndarray, k: np.ndarray,
             into: "np.ndarray | None" = None) -> None:
        """Each map cell (centre ``e``/``n``, side ``size``) writes ``k`` into
        the lattice cells it covers (``into``, default the levels)."""
        g = self.g
        out = self.lab if into is None else into
        nx, ny = out.shape
        for s in np.unique(size):
            at = size == s
            m = max(1, int(round(float(s) / g)))
            i0 = np.floor((e[at] - 0.5 * s - self.x0) / g + 0.5).astype(int)
            j0 = np.floor((n[at] - 0.5 * s - self.y0) / g + 0.5).astype(int)
            for di in range(m):
                for dj in range(m):
                    i, j = i0 + di, j0 + dj
                    ok = (i >= 0) & (i < nx) & (j >= 0) & (j < ny)
                    out[i[ok], j[ok]] = k[at][ok]

    def spread(self, src: np.ndarray) -> np.ndarray:
        """Every cell takes the level of the nearest cell of ``src``; the
        distance to it (m)."""
        from scipy import ndimage
        d, idx = ndimage.distance_transform_edt(~src, return_indices=True)
        self.lab = self.lab[idx[0], idx[1]]
        return d * self.g

    def area(self, mask: np.ndarray) -> float:
        return float(mask.sum()) * self.g * self.g

    def polygon(self, mask: np.ndarray):
        """The ``True`` cells as one geometry (``None`` when none)."""
        from ..airport.deck_signature import _cells_polygon
        return _cells_polygon(mask, np.array([self.x0, self.y0]), self.g)


def _shifted(a: np.ndarray, di: int, dj: int) -> np.ndarray:
    """``a`` read at ``[i + di, j + dj]``, edge cells repeating."""
    p = np.pad(a, 1, mode="edge")
    nx, ny = a.shape
    return p[1 + di:1 + di + nx, 1 + dj:1 + dj + ny]


def _closed(foot: np.ndarray) -> np.ndarray:
    """The footprint with the seams between an object's parts (one lattice
    cell short of their rasterised solids) closed -- its holes are
    NOT filled: a courtyard open to the sky hides no step (12-04f (3))."""
    from scipy import ndimage
    # padded first: a closing erodes the lattice's own edge (border 0)
    return ndimage.binary_closing(np.pad(foot, 1))[1:-1, 1:-1]


def _join_small(sg: _SliceGrid, levels: int) -> None:
    """A slice piece (8-connected) under LEVEL_MIN_M2 joins the level it
    borders most (12-04a (3)); repeated until none is left."""
    from scipy import ndimage
    eight = np.ones((3, 3), dtype=bool)
    for _round in range(8):
        moved = False
        for k in range(levels):
            comp, n = ndimage.label((sg.lab == k) & sg.inside, structure=eight)
            if n == 0:
                continue
            small = np.flatnonzero(np.bincount(comp.ravel())[1:] * sg.g * sg.g
                                   < LEVEL_MIN_M2) + 1
            objs = ndimage.find_objects(comp)
            for c in small:
                sl = objs[c - 1]
                box = tuple(slice(max(0, q.start - 1), q.stop + 1) for q in sl)
                piece = comp[box] == c
                ring = (ndimage.binary_dilation(piece, structure=eight) & ~piece
                        & sg.inside[box])
                nb = sg.lab[box][ring]
                nb = nb[nb != k]
                if len(nb):
                    sg.lab[box][piece] = int(np.bincount(nb).argmax())
                    moved = True
        if not moved:
            return


def _risers(sg: _SliceGrid, ys: np.ndarray, base: int, foot: np.ndarray
            ) -> tuple[np.ndarray, np.ndarray]:
    """``(riser cells, the slice each riser cell is named for)``: the cells
    of the LOWER side of every step (a cell with a higher 8-neighbour) --
    but where that lower cell lies outside the objects' footprint and every
    higher neighbour inside it, those higher cells instead: the step stands
    inside the object (12-04f (3)).  Named for its own slice, or for the
    slice across the step when its own is the pad's (``base``)."""
    y = ys[sg.lab]
    low = np.zeros(sg.lab.shape, dtype=bool)
    high_out = np.zeros(sg.lab.shape, dtype=bool)
    name = np.where(sg.lab != base, sg.lab, -1)
    for di, dj in _NB:
        nl = _shifted(sg.lab, di, dj)
        up = (ys[nl] > y + 1e-6) & _shifted(sg.inside, di, dj)
        low |= up
        high_out |= up & ~_shifted(foot, di, dj)
        name = np.where((name < 0) & up, nl, name)
    moved = low & ~foot & ~high_out            # its higher side is all inside
    riser = low & ~moved
    for di, dj in _NB:
        nl, nm = _shifted(sg.lab, di, dj), _shifted(moved & sg.inside, di, dj)
        take = nm & foot & (y > ys[nl] + 1e-6)
        riser |= take
        name = np.where((name < 0) & take, nl, name)
    return riser & sg.inside, name


def _next_plane(unit: str, taken: _t.Iterable[str]) -> int:
    ks = [pl[1] for r in taken if (pl := plane_of(r)) is not None and pl[0] == unit]
    return max(ks, default=0) + 1


def _owner(cs: _t.Mapping[int, Contacts], P: _t.Any) -> "tuple[int, np.ndarray] | None":
    """The group most contact cells over ``P`` belong to, and its cells' mask."""
    best = None
    for gid, c in cs.items():
        x0, y0, x1, y1 = P.bounds
        box = (c.e >= x0) & (c.e <= x1) & (c.n >= y0) & (c.n <= y1)
        if box.sum() < OWN_CELLS_MIN:
            continue
        inside = box.copy()
        inside[box] = shapely.contains_xy(P, c.e[box], c.n[box])
        k = int(inside.sum())
        if k >= OWN_CELLS_MIN and (best is None or (k, -gid) > (best[0], -best[1])):
            best = (k, gid, inside)
    return None if best is None else (best[1], best[2])


def _base_level(sg: _SliceGrid, own: np.ndarray, read: np.ndarray) -> int:
    """The level most of ``own`` (the airside band, else the objects'
    footprint) reads where a floor reaches it, else most of it, else the
    pad's."""
    for m in (own & read, own, sg.inside):
        if m.any():
            return int(np.bincount(sg.lab[m]).argmax())
    return 0


def _cells_in(sg: _SliceGrid, geo: _t.Any) -> np.ndarray:
    """The pad's cells whose centres lie in ``geo`` (none for ``None``)."""
    if geo is None or geo.is_empty:
        return np.zeros(sg.lab.shape, dtype=bool)
    X, Y = np.meshgrid(sg.x0 + (np.arange(sg.lab.shape[0]) + 0.5) * sg.g,
                       sg.y0 + (np.arange(sg.lab.shape[1]) + 0.5) * sg.g, indexing="ij")
    return sg.inside & shapely.contains_xy(geo, X, Y)


def _slice_one(P: _t.Any, c: Contacts, at: np.ndarray, levels: list, g: float,
               band: _t.Any, keep: _t.Any = None, paved: _t.Any = None
               ) -> "tuple[int, list, list, float] | None":
    """``(base level, [(level, geometry)], [(level, riser geometry)], riser
    m2 outside the closed footprint)`` of one pad, or ``None`` when it stays
    one level (module doc)."""
    h = c.h[at]
    k = level_labels(h, levels)
    on = np.flatnonzero((k >= 0) & c.floored[at])  # a floor anchors a slice; a wall never
    on = on[np.argsort(-h[on], kind="stable")]     # stacked floors: the ground meets the lowest
    sg = _SliceGrid.over(P, g)
    sg.seed(c.e[at][on], c.n[at][on], np.sqrt(c.area[at][on]), k[on])
    if not (sg.lab >= 0).any():
        return None
    read = sg.spread(sg.lab >= 0) <= BEHIND_M        # a floor's reach (the map's own)
    ys = np.array([lv.y for lv in levels])
    foot = np.zeros(sg.lab.shape, dtype=bool)
    sg.seed(c.fe, c.fn, np.sqrt(c.farea), np.ones(len(c.fe), dtype=bool), into=foot)
    foot = _closed(foot)
    front = _cells_in(sg, band)
    reach = _cells_in(sg, paved) & read
    # THE PAD'S OWN LEVEL, AT GRADE (12-04b (2)): the airside band's, else
    # the one the groundside pavement meets (``paved``: the pad within
    # ``pad_frontage_m`` of it), else the largest under the objects -- read
    # where a floor reaches; a deeper level is a slice cut down to its own y
    base = _base_level(sg, front if front.any() else reach if reach.any() else sg.inside & foot,
                       read)
    # the band, the belt along every other pad, collar or pavement the pad
    # meets (``keep``: its step stays inside, never at the outline against
    # a row it cannot meet), the pad's rim beyond the objects and every cell
    # no floor reaches keep the pad's level: every step is at an object's edge
    sg.lab[front | _cells_in(sg, keep) | (sg.inside & ~(read & foot))] = base
    _join_small(sg, len(levels))
    sg.spread(sg.inside)
    present = np.unique(sg.lab[sg.inside])
    if len(present) < 2:
        return None
    if base not in present:
        base = int(max(present, key=lambda q: (sg.area(sg.inside & (sg.lab == q)), -q)))
    riser, name = _risers(sg, ys, base, foot)
    out_m2 = sg.area(riser & sg.inside & ~foot)
    slices, strips = [], []
    for q in (int(x) for x in present if int(x) != base):
        geo = sg.polygon((sg.lab == q) & ~riser)
        geo = valid_area(geo.intersection(P)) if geo is not None else None
        if geo is None or geo.area < LEVEL_MIN_M2:
            continue
        slices.append((q, geo))
        rg = sg.polygon(riser & (name == q))
        if rg is not None:
            strips.append((q, valid_area(rg.intersection(P))))
    if not slices:
        return None
    slices, strips = _sealed(P, slices, strips, g, ys)
    return (base, slices, strips, out_m2) if slices else None


def _sealed(P: _t.Any, slices: list, strips: list, g: float, ys: np.ndarray
            ) -> tuple[list, list]:
    """``(slices, strips)`` with no other piece of the pad within one cell
    (``g``) of a slice, even at a corner where the pad's outline cuts the
    lattice (a shared vertex is a riser vertex, and the seat leaves both
    faces unpinned): a lower slice gives up what lies that close to a
    higher one, the rest of the pad what lies that close to any, each to
    the strip of the slice it gives way to."""
    out: dict[int, list] = {}
    for q, geo in strips:
        out.setdefault(q, []).append(geo)
    got = dict(slices)
    for q in sorted(got, key=lambda k: -ys[k]):
        grown = got[q].buffer(g, join_style=2)
        for p in [p for p in got if ys[p] < ys[q]]:
            cut = valid_area(got[p].intersection(grown))
            if cut.area > 0.0:
                got[p] = valid_area(got[p].difference(grown))
                out.setdefault(q, []).append(cut)
    sliced = [(q, got[q]) for q, _geo in slices if got[q].area >= LEVEL_MIN_M2]
    taken = unary_union([geo for _q, geo in sliced] + [g_ for gs in out.values() for g_ in gs])
    for q, S in sliced:
        band = valid_area(S.buffer(g, join_style=2).intersection(P).difference(taken))
        if not band.is_empty:
            out.setdefault(q, []).append(band)
            taken = taken.union(band)
    keep = {q for q, _geo in sliced}
    return sliced, [(q, valid_area(unary_union(gs))) for q, gs in out.items() if q in keep]


def _keys(pad_regions: _t.Sequence, law: _t.Any) -> dict[str, list[int]]:
    from ..law.tables import is_rigid_role
    out: dict[str, list[int]] = {}
    for i, r in enumerate(pad_regions):
        k = level_pad_ref(r.ref)
        if k is not None and r.polygon is not None and is_rigid_role(law, r.role):
            out.setdefault(k, []).append(i)
    return out


def _neighbours(pad_regions: _t.Sequence, base_regions: _t.Sequence, law: _t.Any
                ) -> "tuple[_t.Any, list, list[int]]":
    """``(tree, geometries, pad index or -1)`` of every feature a slice may
    not meet: each pad piece (a pad, collar, strip, landing) and each
    pavement or structure region."""
    from shapely.strtree import STRtree

    from ..law.tables import is_structure_role, pavement_roles
    paved = set(pavement_roles(law))
    geos: list = []
    owner: list[int] = []
    for i, r in enumerate(pad_regions):
        if r.polygon is not None:
            geos.append(r.polygon)
            owner.append(i)
    for r in base_regions:
        if r.polygon is not None and (r.role in paved or is_structure_role(law, r.role)):
            geos.append(r.polygon)
            owner.append(-1)
    return STRtree(geos), geos, owner


def _belt(P: _t.Any, ix: _t.Collection[int], near: "tuple[_t.Any, list, list[int]]",
          g: float) -> _t.Any:
    """The pad's belt two cells deep along every other feature it meets
    (:func:`_neighbours`): a riser cell and a cell of the pad's own level
    between a slice and the feature."""
    tree, geos, owner = near
    mine = set(ix)
    hits = [geos[int(j)] for j in tree.query(P.buffer(2.0 * g, join_style=2))
            if owner[int(j)] not in mine]
    if not hits:
        return None
    return _grown(hits, 2.0 * g, P)


def _rim(P: _t.Any, g: float) -> _t.Any:
    """The pad within :data:`RIM_CELLS` cells of its own outline (holes
    too): it keeps the pad's level, so every cut is a hole in the piece it
    falls in and the outline stays as it was (:func:`_cut_out`)."""
    inner = valid_area(P.buffer(-RIM_CELLS * g, join_style=2))
    return valid_area(minus(P, inner)) if not inner.is_empty else P


def _cut_out(piece: _t.Any, cut: _t.Any) -> "list | None":
    """The polygons of ``piece`` less ``cut``, or ``None`` when no part of
    the cut reaches into it.  Parts wholly inside the piece, clear of every
    ring, are added as holes (an island a part rings is a piece of its own)
    and each ring of the piece is kept vertex for vertex: an overlay that
    falls back to snap-rounding collapses a thin spike of the outline to a
    line and drops it, and the airside weld on it goes with it (MEASURED
    CYYZ: a 2 m2 spike 280 m from any slice, the apron ``pav105`` moved
    1.16 m).  Any other cut is the overlay's."""
    parts = [p for p in nonempty_polygon_parts(cut) if p.intersects(piece) and not p.touches(piece)]
    if not parts:
        return None
    rings = (piece.exterior, *piece.interiors) if piece.geom_type == "Polygon" else ()
    if rings and all(piece.contains(p) and min(p.distance(r) for r in rings) > 0.0 for p in parts):
        out = shapely.Polygon(piece.exterior.coords, [r.coords for r in piece.interiors]
                              + [p.exterior.coords for p in parts])
        islands = [shapely.Polygon(h.coords) for p in parts for h in p.interiors]
        kept = out.area + sum(q.area for q in islands) + sum(p.area for p in parts)
        if out.is_valid and abs(kept - piece.area) <= 1e-6 * max(piece.area, 1.0):
            return [out, *islands]
    return nonempty_polygon_parts(valid_area(minus(piece, cut)))


def _paved_band(P: _t.Any, near: "tuple[_t.Any, list, list[int]]", d: float) -> _t.Any:
    """The pad within ``d`` of the pavement it meets (:func:`_neighbours`'
    regions, not its pads): where the pad's at-grade level is read."""
    tree, geos, owner = near
    hits = [geos[int(j)] for j in tree.query(P.buffer(d, join_style=2)) if owner[int(j)] < 0]
    if not hits:
        return None
    return _grown(hits, d, P)


def _grown(hits: list, d: float, P: _t.Any) -> _t.Any:
    """``P`` within ``d`` of ``hits`` (each made valid: a region's ring may
    self-touch)."""
    near = valid_area(valid_area(unary_union([valid_area(h) for h in hits]))
                      .buffer(d, join_style=2))
    return valid_area(minus(P, minus(P, near)))


def slice_pads(pad_regions: list, base_regions: _t.Sequence, airport: _t.Any, law: _t.Any,
               grid: float, reg: _t.Any, counts: dict) -> list:
    """``pad_regions`` with every pad its group stands on at two or more
    flat underside levels sliced (module doc); the slices registered on
    ``reg``, a summary in ``counts``."""
    cs = group_contacts(airport)
    if not cs:
        return pad_regions
    from ..law.tables import design as design_law
    near = float(design_law(law).pad_frontage_m)
    air = unary_union([r.polygon for r in base_regions
                       if getattr(r, "side", None) == "airside" and r.polygon is not None])
    taken = {str(r.ref) for r in pad_regions} | set(reg.landings)
    near_tree = _neighbours(pad_regions, base_regions, law)
    drop: set[int] = set()
    add: list = []
    notes: list[str] = []
    outside = 0.0
    for key, ix in sorted(_keys(pad_regions, law).items()):
        P = valid_area(unary_union([pad_regions[i].polygon for i in ix]))
        own = _owner(cs, P) if not P.is_empty else None
        if own is None:
            continue
        gid, at = own
        c = cs[gid]
        levels = read_levels(c.h[at], c.floored[at], c.area[at])
        if len(levels) < 2:
            continue
        band = (valid_area(air.buffer(near, join_style=2).intersection(P))
                if not air.is_empty and air.distance(P) <= near else None)
        keep = [k for k in (_belt(P, ix, near_tree, float(grid)), _rim(P, float(grid)))
                if k is not None and not k.is_empty]
        got = _slice_one(P, c, at, levels, float(grid), band,
                         valid_area(unary_union(keep)) if keep else None,
                         _paved_band(P, near_tree, near))
        if got is None:
            continue
        base, slices, strips, out_m2 = got
        outside += out_m2
        tmpl = pad_regions[ix[0]]
        unit = plane_origin_ref(key) if plane_of(key) is not None else key
        names: dict[int, str] = {}
        for q, _geo in slices:
            names[q] = plane_ref(unit, _next_plane(unit, taken))
            taken.add(names[q])
        # the pad's own piece stands a cell clear of every slice (``_sealed``:
        # cut off the slices' own grown outline, never one recomputed from
        # the strips, whose float edges would leave a spike at a corner)
        rest = [geo for _q, geo in slices] + [geo for _q, geo in strips] + [
            geo.buffer(float(grid), join_style=2) for _q, geo in slices]
        cut = valid_area(unary_union(rest))
        for i in ix:
            # a piece no slice reaches is kept as it is; one it reaches keeps
            # its rings (:func:`_cut_out`)
            r = pad_regions[i]
            left = _cut_out(r.polygon, cut)
            if left is None:
                continue
            drop.add(i)
            add += [_dc.replace(r, polygon=q) for q in left]
        reg.underside_levels[key] = levels[base].y
        for q, geo in slices:
            ref = names[q]
            area = sum(p.area for p in nonempty_polygon_parts(geo))
            add += [_dc.replace(tmpl, ref=ref, polygon=p) for p in nonempty_polygon_parts(geo)]
            reg.landings[ref] = {"block": key, "y": round(levels[q].y - levels[base].y, 3),
                                 "y_feet": levels[q].y, "deck": None, "kind": UNDERSIDE_KIND,
                                 "witness": "underside", "gid": int(gid),
                                 "cells": levels[q].cells, "area_m2": round(area, 1)}
            reg.underside_levels[ref] = levels[q].y
        for q, geo in strips:
            if q in names:
                add += [_dc.replace(tmpl, ref=names[q] + STRIP_SUFFIX, polygon=p)
                        for p in nonempty_polygon_parts(geo)]
        notes.append(f"{key} g{gid}: " + ", ".join(
            f"{names.get(i, key)} y {lv.y:+.2f} ({lv.area_m2:g} m2)"
            for i, lv in enumerate(levels) if i == base or i in names))
    if not notes:
        return pad_regions
    counts["underside_slices"] = len(notes)
    # 12-04f (3): a riser stands inside its object's footprint (closed);
    # what does not is listed, never hidden
    counts["underside_riser_outside_m2"] = round(outside, 1)
    counts["underside_slice_list"] = "; ".join(notes)
    return [r for i, r in enumerate(pad_regions) if i not in drop] + add

