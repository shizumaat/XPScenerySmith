"""OLD FLAT TREES that are not library forests, and their X-Plane 12 3D
upgrade (issue #1710; the offer, the record and the Undo are issue
#1360's, :mod:`.pack_forests`).

Owner (2026-10-30, 2026-11-02): KIDA's trees are 80 pack-local OBJ files
of flat crossed quads; EPWA ships its own flat ``vegetation/
forest_mix_full.for``.  Neither had an X-Plane 12 3D equivalent in the
#1360 map, which names only X-Plane's own flat forests.  Any pack:

* A FLAT TREE OBJECT — :func:`flat_trees`: a pack-local OBJ whose file or
  texture name has a tree word (:data:`.pack_trees_map.TREE_WORDS`), that
  is made ONLY of quads (every pair of triangles has four vertices;
  nothing draped, nothing animated), nearly all of them upright
  (:data:`UPRIGHT_MIN`) — or, with a few stray triangles or flat pieces
  (:func:`_billboards_but_strays`, issue #2300), nearly all of whose area
  above its ground is crossed full-height billboards.  Its trees are
  read from the file: the quads whose plan centres lie within
  :data:`TREE_RADIUS_M` are one tree (a crossed billboard), its height
  the quads' vertical extent.  The species is the name's
  (:data:`.pack_trees_map.NAME_FAMILY`); a name with none is a conifer
  when its billboards are narrow (:data:`CONIFER_ASPECT`), broadleaf
  otherwise, and shrubs under :data:`SHRUB_M`.  A generic class (no
  species word) takes the species of the tile's climate
  (:func:`object_family`, issue #1965: a narrow billboard in the tropics
  is a palm).  A real 3D tree (a mesh, not quads) is never one.
* THE UPGRADE OF ONE — :func:`convert_objects`: X-Plane 12 exports no 3D
  tree object, only per-species 3D FORESTS, so each placement of the
  object becomes POINT forests (one point per tree, parameter
  :data:`POINT_FOREST`) of that species at the size nearest each tree's
  height; the object's definition and its rows leave the DSF.
* A PACK'S OWN FLAT ``.for`` — :func:`local_forest_target`: tree type
  from its ``TREE`` rows (narrow billboards are conifers; a mix of both
  is ``mixed``), sparse from ``SPACING``, the ``lib/g8`` forest of that
  type in the tile's climate (:mod:`.pack_climate`); one the name calls
  a palm takes the region's palm species.  LOW VEGETATION (a mean
  height under ``SHRUB_M + 1``, or every tree under
  :data:`GROUND_COVER_M`) never maps to X-Plane 12's 3D shrub forests,
  which are small trees (issue #1920); it maps by its own class
  (:data:`.pack_trees_map.LOW_CLASS`): GRASS when the name says grass,
  reed or flowers (:data:`.pack_trees_map.GRASS_WORDS`) or every tree is
  under :data:`GROUND_COVER_M` — it keeps its own flat file (the grass
  planter is deferred to Beta 8, owner 2026-11-07) — otherwise X-Plane
  12's 3D SHRUBS — but a
  low tree the name calls a species (a short palm, a young fir) or whose
  billboards are a conifer's keeps its own flat file, as does a class
  whose planters all stand taller than its cap.  A taller ``.for`` the
  name calls grass or reed (giant cane) keeps its own file too: never trees.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import os
import re
import typing as _t

import numpy as np
from scipy.spatial import cKDTree

from ..geom.place_matrix import OBJECT_METRES, XPLANE_EARTH_R
from .dsf_additions import def_insert_at
from .obj8 import _to_frame, parse_obj8, resolve_resource
from .pack_art import MissingDef, declared_definitions, omit_definitions
from .pack_climate import Climate, g8_forest, regional_family
from .pack_trees_map import (
    FAMILIES,
    GRASS_WORDS,
    LOW_CLASS,
    NAME_CLASS,
    NAME_FAMILY,
    PLANTERS,
    TREE_WORDS,
)

__all__ = ["FlatTrees", "flat_trees", "local_forest_target", "for_top_m",
           "read_for", "is_sparse", "name_words", "object_family",
           "convert_objects", "body_base", "POINT_FOREST"]

#: quads whose plan centres are this close are one tree
TREE_RADIUS_M = 1.0
#: a quad whose height is under this share of its width lies flat (a
#: billboard stands up)
UPRIGHT_SHARE = 0.25
#: the share of a flat tree object's quads that must stand up
UPRIGHT_MIN = 0.95
#: with strays: the share of its billboards that span their tree (stand
#: on its foot, at least half its height) — a 3D tree's fronds and a
#: building's windows do not (issue #2300)
FULL_MIN = 0.9
#: ... a billboard's foot is within this share of its tree's height
FOOT_SHARE = 0.15
#: ... and its centre within this share of its width of the tree's (a
#: pole's or a plank's faces stand around their centre)
CENTRE_SHARE = 0.12
#: ... and a tree's quads cross at this sine or more (a window's panes and
#: a sign's two faces are parallel)
CROSS_MIN = 0.3
#: billboard width / height under which an unnamed tree is a conifer
CONIFER_ASPECT = 0.55
#: an unnamed broadleaf whose median tree is lower than this is shrubs
SHRUB_M = 3.0
#: a ``.for`` whose trees are all lower than this is ground cover
GROUND_COVER_M = 1.5
#: a ``.for`` whose mean spacing exceeds this is sparse
SPARSE_SPACING_M = 10.0
#: DSF polygon parameter of a point forest at full density (512 + 255)
POINT_FOREST = 767
#: X-Plane's earth radius, metres (local frame -> degrees)
EARTH_R = XPLANE_EARTH_R

_WORD = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])")
_BODY = re.compile(r"__b\d+(?:_[0-9a-f]+)?\.obj$", re.IGNORECASE)


@_dc.dataclass(frozen=True)
class FlatTrees:
    """The trees of one flat tree object: ``family`` (a
    :data:`.pack_trees_map.FAMILIES` key, the temperate choice) and
    ``(x, z, height)`` each; ``cls`` is the generic class
    (:data:`.pack_trees_map.NAME_CLASS`) when no species word named it,
    so the region picks the species (:func:`object_family`)."""

    family: str
    trees: tuple[tuple[float, float, float], ...]
    cls: str = ""


def object_family(ft: FlatTrees, climate: Climate | None) -> str:
    """The X-Plane 12 family a flat tree object takes in ``climate``
    (issue #1965): its species when its name gives one, else its class's
    species in the region."""
    return (regional_family(ft.cls, climate) or ft.family) if ft.cls else ft.family


def name_words(path: str) -> set[str]:
    """The lower-cased words of a file name's stem (``KIDA_Veg_Fir_01``
    -> kida, veg, fir; ``TreeOak`` -> tree, oak)."""
    stem = os.path.splitext(os.path.basename(path.replace("\\", "/")))[0]
    return {w.lower() for w in _WORD.findall(stem)}


def body_base(path: str) -> str:
    """The original's path of a split body this writer minted
    (``obj8_split``: ``<stem>__b<k>[_<tag>].obj``); others unchanged."""
    return _BODY.sub(".obj", path)


def _texture(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                tok = raw.split()
                if tok and tok[0] == "TEXTURE" and len(tok) > 1:
                    return tok[1]
                if tok and tok[0] in ("POINT_COUNTS", "VT"):
                    break
    except OSError:
        pass
    return ""


def _quads(path: str) -> tuple[np.ndarray, bool, float] | None:
    """Per quad ``(cx, cz, ymin, ymax, width, area, x0, z0,
    x1, z1)`` (its two plan ends), whether the file is
    ONLY quads, and the area of all it draws above its ground (y 0);
    ``None`` with a drape or an animation."""
    try:
        g = parse_obj8(path)
    except Exception:
        return None
    m = g.solid.shape[0]
    if (not m or g.draped.shape[0]
            or (g.animated.shape[0] and g.animated.any())):
        return None
    v = g.vertices[g.solid]
    area = np.linalg.norm(np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0]), axis=1) / 2
    drawn = float(area[v[:, :, 1].max(axis=1) > 0.0].sum())
    tris = g.solid.tolist()
    first = []
    k = 0
    while k + 1 < m:                # a stray shifts no later pair
        quad = len(set(tris[k] + tris[k + 1])) == 4
        if quad:
            first.append(k)
        k += 2 if quad else 1
    if not first:
        return None
    at = np.asarray(first)
    p = np.concatenate([v[at], v[at + 1]], axis=1)      # (q, 6, 3)
    lo, hi = p.min(axis=1), p.max(axis=1)
    width = np.maximum(hi[:, 0] - lo[:, 0], hi[:, 2] - lo[:, 2])
    along = np.where(hi[:, 0] - lo[:, 0] >= hi[:, 2] - lo[:, 2], 0, 2)
    row = np.arange(len(at))
    run = p[row, :, along]
    ends = [p[row, k][:, [0, 2]] for k in (run.argmin(axis=1), run.argmax(axis=1))]
    q = np.column_stack([(lo[:, 0] + hi[:, 0]) / 2, (lo[:, 2] + hi[:, 2]) / 2,
                         lo[:, 1], hi[:, 1], width, area[at] + area[at + 1], *ends])
    return q, 2 * len(first) == m, drawn


def _halves_at_their_axis(q: np.ndarray) -> np.ndarray:
    """``q`` with each HALF billboard's centre (one ending at a wider one's
    centre, within a quarter of its width: 3S7's bushes are a whole quad
    crossed by two halves) moved to that centre: one tree, not three."""
    tree, out = cKDTree(q[:, :2]), q.copy()
    for k, r in enumerate(q):
        for end in (r[6:8], r[8:10]):
            d, j = tree.query(end)
            if j != k and d <= min(TREE_RADIUS_M, 0.25 * r[4]) and q[j, 4] > r[4]:
                out[k, :2] = q[j, :2]
    return out


def _billboards_but_strays(q: np.ndarray, drawn: float, trees: list[list[float]],
                           of: list[int]) -> bool:
    """Whether upright quads ``q``, read as ``trees`` (``of``: each quad's),
    are a billboard object but for strays (issue #2300; owner 2026-11-28:
    replace the whole object): :data:`UPRIGHT_MIN` of the area ``drawn``
    above ground is theirs, :data:`FULL_MIN` of them crossed (through the
    tree's centre, two or more a tree) and spanning their tree."""
    if len(q) < 2 * len(trees) * FULL_MIN or q[:, 5].sum() < UPRIGHT_MIN * drawn:
        return False
    t = np.asarray(trees)[of]
    h = t[:, 3] - t[:, 2]
    count = np.bincount(of)
    off = np.hypot(*(q[:, k] - (np.bincount(of, q[:, k]) / count)[of] for k in (0, 1)))
    full = (off <= CENTRE_SHARE * q[:, 4]) & (q[:, 2] - t[:, 2] <= FOOT_SHARE * h) & (
        q[:, 3] - q[:, 2] >= h / 2)
    ux, uz = ((q[:, 8:10] - q[:, 6:8]) / np.maximum(q[:, 4:5], 1e-6)).T
    lead = np.unique(of, return_index=True)[1][of]
    turn = np.zeros(len(trees))             # its quads' widest crossing
    np.maximum.at(turn, of, np.abs(ux * uz[lead] - uz * ux[lead]))
    return bool((full & (turn[of] >= CROSS_MIN)).mean() >= FULL_MIN)


def _cluster(q: np.ndarray) -> tuple[list[list[float]], list[int]]:
    """Trees ``[x, z, ymin, ymax]`` from upright quads, and the tree of
    each quad."""
    of: list[int] = []
    cells: dict[tuple[int, int], list[int]] = {}
    trees: list[list[float]] = []
    r2 = TREE_RADIUS_M ** 2
    for cx, cz, y0, y1 in q[:, :4].tolist():
        i, j = math.floor(cx / TREE_RADIUS_M), math.floor(cz / TREE_RADIUS_M)
        hit = None
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                for k in cells.get((i + di, j + dj), ()):
                    t = trees[k]
                    if (t[0] - cx) ** 2 + (t[1] - cz) ** 2 <= r2:
                        hit = k
                        break
                if hit is not None:
                    break
            if hit is not None:
                break
        if hit is None:
            cells.setdefault((i, j), []).append(len(trees))
            hit = len(trees)
            trees.append([cx, cz, y0, y1])
        else:
            t = trees[hit]
            t[2], t[3] = min(t[2], y0), max(t[3], y1)
        of.append(hit)
    return trees, of


def _family(words: _t.Iterable[str], q: np.ndarray, heights: list[float]
            ) -> tuple[str, str]:
    """``(family, generic class)``: a species word wins, then a generic
    word, then the billboards' shape (the class ``""`` for a species)."""
    words = sorted(words)
    for w in words:
        if w in NAME_FAMILY and w not in NAME_CLASS:
            return NAME_FAMILY[w], ""
    for w in words:
        if w in NAME_CLASS:
            return NAME_FAMILY[w], NAME_CLASS[w]
    aspect = float(np.median(q[:, 4] / np.maximum(q[:, 3] - q[:, 2], 1e-6)))
    if aspect < CONIFER_ASPECT:
        return NAME_FAMILY["conifer"], "conifer"
    if heights and float(np.median(heights)) < SHRUB_M:
        return NAME_FAMILY["shrub"], ""
    return NAME_FAMILY["broadleaf"], "broadleaf"


def flat_trees(path: str) -> FlatTrees | None:
    """THE CHECK for one object file: its trees and species, or ``None``
    when it is not a flat tree object (module doc).  Memoised on the
    file's size and time: every build of the pack asks again."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (os.path.abspath(path), st.st_size, st.st_mtime_ns)
    if key not in _MEMO:
        _MEMO[key] = _read_trees(path)
    return _MEMO[key]


_MEMO: dict[tuple[str, int, int], FlatTrees | None] = {}


def _read_trees(path: str) -> FlatTrees | None:
    words = name_words(path)
    tex = _texture(path)
    if not (words | name_words(tex)) & TREE_WORDS:
        return None
    read = _quads(path)
    if read is None:
        return None
    q, only, drawn = read
    upright = q[:, 3] - q[:, 2] >= np.maximum(UPRIGHT_SHARE * q[:, 4], 0.05)
    only = only and upright.mean() >= UPRIGHT_MIN
    q = q[upright] if only else _halves_at_their_axis(q[upright])
    trees, of = _cluster(q)
    if not trees or not (only or _billboards_but_strays(q, drawn, trees, of)):
        return None
    heights = [t[3] - t[2] for t in trees]
    fam, cls = _family(sorted(words) + sorted(name_words(tex)), q, heights)
    return FlatTrees(fam, tuple((t[0], t[1], t[3] - t[2]) for t in trees), cls)


def _size_for(family: str, height: float) -> str:
    """The family member whose height is nearest ``height`` (by ratio)."""
    sizes = FAMILIES[family]
    h = max(height, 0.1)
    return min(sizes, key=lambda s: abs(math.log(h / s[1])))[0]


# ── a pack's own .for ────────────────────────────────────────────────────

def read_for(path: str
              ) -> tuple[list[float], list[tuple[float, float, float]]] | None:
    """A ``.for``'s ``SPACING`` and ``TREE`` rows as ``(freq, aspect,
    max height)``; ``None`` when unreadable or treeless."""
    spacing: list[float] = []
    rows: list[tuple[float, float, float]] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                tok = raw.split()
                if not tok:
                    continue
                try:
                    if tok[0] == "SPACING" and len(tok) >= 3:
                        spacing = [float(tok[1]), float(tok[2])]
                    elif tok[0] == "TREE" and len(tok) >= 9:
                        w, h = float(tok[3]), float(tok[4])
                        rows.append((max(float(tok[6]), 0.0),
                                     w / h if h > 0 else 1.0, float(tok[8])))
                except ValueError:
                    continue
    except OSError:
        return None
    return (spacing, rows) if rows else None


def for_top_m(path: str) -> float | None:
    """The tallest tree a ``.for`` file draws; ``None`` when unreadable."""
    read = read_for(path)
    return None if read is None else max(r[2] for r in read[1])


def is_sparse(spacing: _t.Sequence[float]) -> bool:
    """Whether a ``.for``'s ``SPACING`` is a sparse forest's."""
    return bool(spacing) and sum(spacing) / 2 > SPARSE_SPACING_M


def local_forest_target(path: str, climate: Climate | None = None,
                        name: str = "") -> str:
    """The X-Plane 12 3D forest for a pack's own flat ``.for`` in
    ``climate`` (``None``: the temperate default); ``""`` for ground
    cover or an unreadable file (module doc).  ``name``: the path whose
    words name the plant, when it is not the file's own."""
    read = read_for(path)
    if read is None:
        return ""
    spacing, rows = read
    total = sum(r[0] for r in rows) or float(len(rows))
    wt = [(r[0] or 1.0) / total for r in rows]
    tall = sum(w * r[2] for w, r in zip(wt, rows, strict=True))
    coni = sum(w for w, r in zip(wt, rows, strict=True) if r[1] < CONIFER_ASPECT)
    top = max(r[2] for r in rows)
    if top < GROUND_COVER_M or tall < SHRUB_M + 1.0:
        # LOW VEGETATION STAYS LOW (#1920): X-Plane 12's ``shrb_*`` forests
        # draw 2-13 m trees (``1200 forests/sum/shrub_tmp.for``: ash,
        # aspen, locust) — the owner's LGAV read: grass by the runways
        # came out as small trees.  Shrubs take barberry; grass keeps its own.
        return _planter(low_class(name or path, top, coni))
    words = name_words(name or path)
    if words & GRASS_WORDS:
        return ""           # tall reeds or grass are never trees
    if any(w.startswith("palm") for w in words):
        # a palm stays a palm, the region's (issue #1965)
        return _size_for(regional_family("palm", climate), tall)
    kind = ("coni" if coni >= 0.75 else "broad" if coni <= 0.25 else "mixed")
    return g8_forest(kind, is_sparse(spacing), climate)


def low_class(path: str, top: float, coni: float) -> str:
    """``"grass"`` | ``"shrub"`` for a pack's own low ``.for`` (module
    doc); ``""`` for a low TREE, which keeps its own file.  ``top`` is
    its tallest tree, ``coni`` its conifer share."""
    words = name_words(path)
    if words & GRASS_WORDS or top < GROUND_COVER_M:
        return "grass"
    shrubs = NAME_FAMILY["shrub"]
    if coni >= 0.75 or any(NAME_FAMILY.get(w, shrubs) != shrubs
                           or w.endswith(("tree", "trees")) for w in words):
        return ""
    return "shrub"


def _planter(cls: str) -> str:
    """The first planter of ``cls`` within its height cap; ``""`` when
    none is (or no class)."""
    cap, order = LOW_CLASS.get(cls, (0.0, ()))
    return next((p for p in order if PLANTERS[p][0] <= cap), "")


# ── the rewrite ──────────────────────────────────────────────────────────

def _tile_box(lines: _t.Sequence[str]) -> tuple[float, float, float, float] | None:
    want = {"sim/west": 0, "sim/south": 1, "sim/east": 2, "sim/north": 3}
    box = [math.nan] * 4
    for raw in lines:
        tok = raw.split()
        if tok[:1] == ["PROPERTY"] and len(tok) >= 3 and tok[1] in want:
            try:
                box[want[tok[1]]] = float(tok[2])
            except ValueError:
                pass
        elif tok[:1] and tok[0].endswith("_DEF"):
            break
    return None if any(math.isnan(v) for v in box) else tuple(box)


def _placements(lines: _t.Sequence[str], wanted: _t.Mapping[int, str]
                ) -> dict[str, list[tuple[float, float, float]]]:
    out: dict[str, list[tuple[float, float, float]]] = {p: [] for p in wanted.values()}
    for raw in lines:
        tok = raw.split()
        if len(tok) >= 5 and tok[0] in ("OBJECT", "OBJECT_MSL", "OBJECT_AGL"):
            try:
                i = int(tok[1])
                if i in wanted:
                    out[wanted[i]].append((float(tok[2]), float(tok[3]), float(tok[4])))
            except ValueError:
                continue
    return out


def _points(place: tuple[float, float, float], trees: FlatTrees, box
            ) -> dict[str, list[tuple[float, float]]]:
    lon0, lat0, heading = place
    k_lat = 180.0 / (math.pi * EARTH_R)
    k_lon = k_lat / max(math.cos(math.radians(lat0)), 1e-6)
    out: dict[str, list[tuple[float, float]]] = {}
    for x, z, h in trees.trees:
        e, n = _to_frame(OBJECT_METRES, heading, x, z)
        lon, lat = lon0 + e * k_lon, lat0 + n * k_lat
        if box is not None and not (box[0] <= lon <= box[2] and box[1] <= lat <= box[3]):
            continue
        out.setdefault(_size_for(trees.family, h), []).append((lon, lat))
    return out


def convert_objects(edited: str, pristine: str, families: _t.Mapping[str, str],
                    pack_root: str) -> tuple[str, int, int]:
    """THE REWRITE (pure but for reading the object files): ``edited``
    with every placement of each object ``families`` names (declared
    path -> family) — read from the PRISTINE rows, so a split body the
    placement write made of it is the same tree — turned into point
    forests, and the object's definitions (its bodies too) gone.
    Returns the text, the objects converted and the trees placed."""
    if not families:
        return edited, 0, 0
    trees: dict[str, FlatTrees] = {}
    for path in families:
        phys = resolve_resource(path.replace("\\", "/").replace(":", "/"),
                                pack_root, None)
        ft = flat_trees(phys) if phys else None
        if ft is not None:
            trees[path] = FlatTrees(families[path], ft.trees)
    if not trees:
        return edited, 0, 0
    plines = pristine.splitlines()
    pdecl = declared_definitions(plines)["object"]
    places = _placements(plines, {i: p for i, p in enumerate(pdecl) if p in trees})
    edecl = declared_definitions(edited.splitlines())["object"]
    gone = [MissingDef("object", i, p) for i, p in enumerate(edecl)
            if p in trees or body_base(p) in trees]
    text, _counts = omit_definitions(edited, gone)
    lines = text.splitlines(keepends=True)
    box = _tile_box(lines)
    polys = list(declared_definitions(lines)["polygon"])
    blocks: list[str] = []
    new_defs: list[str] = []
    placed = 0
    for path in sorted(trees):
        for place in places.get(path, ()):
            for target, pts in sorted(_points(place, trees[path], box).items()):
                if target not in polys:
                    polys.append(target)
                    new_defs.append(f"POLYGON_DEF {target}\n")
                blocks.append(f"BEGIN_POLYGON {polys.index(target)} {POINT_FOREST} 2\n"
                              "BEGIN_WINDING\n")
                blocks.extend(f"POLYGON_POINT {lon:.9f} {lat:.9f}\n" for lon, lat in pts)
                blocks.append("END_WINDING\nEND_POLYGON\n")
                placed += len(pts)
    # the new definitions after the dump's last POLYGON_DEF (DSFTool's
    # order, never after a NETWORK_DEF -- #2291), the polygons after
    # every definition
    at_def = def_insert_at(lines, "POLYGON_DEF")
    at = max(_after_definitions(lines), at_def)
    return ("".join(lines[:at_def] + new_defs + lines[at_def:at] + blocks + lines[at:]),
            len(trees), placed)


def _after_definitions(lines: _t.Sequence[str]) -> int:
    """The line index just after the dump's last ``*_DEF`` row."""
    last = 0
    for k, raw in enumerate(lines):
        kw = raw.split(None, 1)[0] if raw.strip() else ""
        if kw.endswith("_DEF"):
            last = k + 1
        elif kw in ("OBJECT", "OBJECT_MSL", "OBJECT_AGL", "BEGIN_POLYGON",
                    "BEGIN_SEGMENT", "BEGIN_SEGMENT_CURVED", "BEGIN_PATCH"):
            break
    return last
