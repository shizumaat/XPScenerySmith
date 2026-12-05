"""A THIRD-PARTY LIBRARY's flat ``.for`` in an airport pack's DSF, and its
X-Plane 12 3D forest (issue #2300 (b)): a file that resolves outside the
pack and outside X-Plane's own scenery.

It is targeted from its ``TREE`` rows as the pack's own is
(``pack_trees.local_forest_target``), by its VIRTUAL path's words: such a
library names the plant in the path (``.../conifer/cold_dry.for``) and the
file itself only ``forest.for``.  A TREE forest only: a shared library
holds every kind of thing drawn as billboards, so each of these keeps its
own file —

* low vegetation (the pack's own takes a planter at its plant count, read
  from the pack's file: ``pack_trees_density``);
* a path that names something other than a tree (:data:`NOT_TREES`);
* a file with no plant taller than X-Plane 12's biggest shrub
  (:data:`SHRUB_TOP_M`): shrubs and hedges, where a forest grows 20 m;
* scattered things wider apart than :data:`MAX_SPACING_M`: the target's
  plants stand about 20 m apart, so it would draw several for each one.

Any library, any pack: no row names one.
"""
from __future__ import annotations

from .pack_climate import Climate, g8_forest
from .pack_trees import is_sparse, local_forest_target, name_words, read_for
from .pack_trees_map import FAMILIES, GRASS_WORDS, NAME_CLASS, NAME_FAMILY, PLANTERS

__all__ = ["library_forest_target"]

#: a word anywhere in the virtual path that says: not a tree
NOT_TREES = GRASS_WORDS | frozenset({
    "boat", "boats", "ship", "ships", "vehicle", "vehicles", "car", "cars",
    "people", "person", "animal", "animals", "fence", "fences",
    "hedge", "hedges", "shrub", "shrubs", "shrb", "bush", "bushes",
    "plant", "plants", "crop", "crops", "corn", "maize", "wheat",
    "vine", "vines", "vineyard", "vineyards", "vitis", "sunflower",
    "sunflowers", "pasture", "agriculture", "lawn", "fern", "ferns"})
#: X-Plane 12's biggest shrub, metres
SHRUB_TOP_M = max(h for p, h in FAMILIES[NAME_FAMILY["shrub"]])
#: the mean spacing past which a forest would multiply the plants (half
#: as wide again as the sparse ``lib/g8`` forests' 20 m)
MAX_SPACING_M = 30.0
#: words of one tree kind, and of both
_CONIFER = frozenset(w for w, f in NAME_FAMILY.items() if "/coniferous/" in f
                     ) | {"conifers", "pines", "firs", "spruces"}
_BROAD = frozenset(w for w, f in NAME_FAMILY.items() if "/deciduous/" in f
                   ) | frozenset(w for w, c in NAME_CLASS.items()
                                 if c == "broadleaf") | {"mixed", "mix"}


def library_forest_target(path: str, virtual: str, climate: Climate | None
                          ) -> str:
    """The X-Plane 12 3D forest for the library file ``path`` a DSF names
    ``virtual``, in ``climate``; ``""`` when it keeps its own (module
    doc)."""
    parts = virtual.replace("\\", "/").split("/")
    if NOT_TREES & set().union(*(name_words(p) for p in parts)):
        return ""
    read = read_for(path)
    if read is None:
        return ""
    spacing, rows = read
    if (max(r[2] for r in rows) <= SHRUB_TOP_M
            or (spacing and sum(spacing) / 2 > MAX_SPACING_M)):
        return ""
    want = local_forest_target(path, climate, virtual)
    if want in PLANTERS:
        return ""
    words = set().union(*(name_words(p) for p in parts[-2:]))
    if want.startswith("lib/g8/") and words & _CONIFER and not words & _BROAD:
        # the name knows better than the billboards' shape: spreading pines
        return g8_forest("coni", is_sparse(spacing), climate)
    return want
