"""OLD FLAT FORESTS in an airport pack's DSF, and their X-Plane 12 3D
upgrade (issue #1360).

Owner (2026-10-26): "identify if the airport uses x-plane 11 style .for
resources that are the old flat planes, and ask the user if they would
like to update their resources to point to the equivalent 3D x-plane 12
resources."  This module owns the pure halves, any pack, any tile:

* THE CHECK — :func:`old_forests`: every ``POLYGON_DEF`` of a DSFTool
  dump that names a ``.for`` file, resolved the way X-Plane resolves it
  (``obj8.resolve_resource``: the pack folder first, then the installed
  libraries), whose file is FLAT — :func:`for_kind`: a ``.for`` with any
  ``SHADER_3D`` or ``MESH`` line draws 3D trees (X-Plane 12's forest
  format; a 3D file may still carry a few ``TREE`` lines for its last
  billboard step), one with ``TREE`` lines and neither is the old flat
  kind.  A definition that does not resolve is not judged here (the
  missing-art check owns it, ``pack_art``).
* THE MAP — each flat file X-Plane itself ships gets its 3D target from
  ``pack_forests_map.FOREST_MAP``, and only when THIS install provides
  that target as 3D: a merged export that resolves to a 3D file, or a
  name only a seasonal / excluding export provides (X-Plane 12 is the
  only version with those, and every ``.for`` it exports through them is
  3D — the listing the map cites; the merged library index does not
  carry them, ``agp_reader.other_export_names``).  An X-Plane 11 install
  has neither, and is offered nothing.  A flat file the map does not
  name is UNMAPPED: reported, never guessed.
* A PACK'S OWN TREES (issue #1710, :mod:`.pack_trees`): its own flat
  ``.for`` maps to the 3D forest of the tree type and density its
  ``TREE`` rows read (``pack_trees.local_forest_target``; its grass and
  shrubs to X-Plane 12 ground cover of no greater height), and its own
  flat tree OBJECTS (``kind="object"``) to the X-Plane 12 3D tree
  species of the same kind — under the same "this install provides it
  as 3D" rule.  A THIRD-PARTY LIBRARY's flat ``.for`` (issue #2300) is
  read from its ``TREE`` rows too, trees only (:mod:`.pack_trees_library`);
  a file X-Plane itself ships has the map alone.  All in the tile's CLIMATE (issue #1965,
  :mod:`.pack_climate`): the ``climate`` argument of :func:`old_forests`.
* POLYGONS TOO SMALL for the target's spacing keep the pack's file
  (issue #2250, :mod:`.pack_trees_area`).
* THE RENAME — :func:`_rename_definitions`: the dump text with the mapped
  ``POLYGON_DEF`` rows pointing at their targets.  Only those rows change;
  every polygon keeps its index, its points and every other byte.
  :func:`apply_upgrade` is the rename plus the tree objects' rewrite
  (``pack_trees.convert_objects``): what the DSF write applies.

The rewrite itself is ``dsf_write.write_pack``'s (``forests=``): the
pristine DSF stays as ``<name>.dsf.anchor_bak``, the record beside it
gains ``forest_upgrade`` (:func:`record`), and every later write of the
DSF re-applies it while the pristine file is the one it was accepted
for (:func:`recorded`).
"""
from __future__ import annotations

import dataclasses as _dc
import hashlib
import math
import os
import typing as _t

from . import pack_trees as _pt
from . import pack_trees_area as _area
from . import pack_trees_clear as _clear
from . import pack_trees_density as _density
from .obj8 import resolve_resource
from .pack_art import FIRST_PATHS, count_uses, declared_definitions
from .pack_climate import Climate
from .pack_forests_map import FOREST_MAP
from .pack_trees_library import library_forest_target
from .pack_trees_map import FAMILIES, GRASS_M, PLANTERS

__all__ = ["old_forests",
           "renames_of", "apply_upgrade", "record",
           "recorded", "recorded_version", "converted_objects",
           "without_converted", "CONVERTED_SKIP", "clear_strips", "summary",
           "log_line", "target_lines", "RECORD_KEY", "UPGRADE_VERSION"]

#: the key of the record row (``o4_placement_provenance.json``)
RECORD_KEY = "forest_upgrade"
#: the upgrade's rules (the map and the strip clearing): a record written
#: under another is stale and re-applied from the pristine DSF (#1920 —
#: 1: the first map; 2: low vegetation stays low, trees off the strips;
#: 3: low vegetation takes X-Plane 12 ground cover, only grass on strips;
#: 4: shrubs are barberry, and the pack's own kept tall vegetation is
#: cleared off the strips too — RULINGS 2026-11-06d (7)(8);
#: 5: grass-class files keep the pack's own flat file, no 3D grass
#: planter — owner 2026-11-07, deferred to Beta 8;
#: 6: the species and forests of the tile's climate, issue #1965)
UPGRADE_VERSION = 6
#: a ``.for`` line keyword that only X-Plane 12's 3D trees use
KEYWORDS_3D = frozenset({"SHADER_3D", "MESH"})


@_dc.dataclass(frozen=True)
class OldForest:
    """One flat forest the DSF declares.  ``index`` is its position among
    the polygon definitions, ``uses`` the polygons that draw it,
    ``target`` its 3D replacement (``""`` = unmapped), ``local`` whether
    the file is the pack's own; ``kind`` ``"polygon"`` (a ``.for``) or
    ``"object"`` (a flat tree object, issue #1710: ``index`` counts the
    object definitions and ``target`` is a ``pack_trees_map.FAMILIES``
    key)."""

    index: int
    path: str
    uses: int = 0
    target: str = ""
    local: bool = False
    kind: str = "polygon"

    def to_dict(self) -> dict[str, _t.Any]:
        return _dc.asdict(self)


def for_kind(path: str) -> str | None:
    """``"3d"`` | ``"flat"`` for a ``.for`` file, ``None`` when it is
    neither (unreadable, or no tree in it)."""
    trees = False
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                kw = raw.split(None, 1)[0] if raw.strip() else ""
                if kw in KEYWORDS_3D:
                    return "3d"
                trees = trees or kw == "TREE"
    except OSError:
        return None
    return "flat" if trees else None


def forest_key(resolved: str, default_scenery: str) -> str:
    """The :data:`FOREST_MAP` key of a resolved file: ``<library>/<file>``
    under X-Plane's ``Resources/default scenery``; ``""`` elsewhere."""
    try:
        rel = os.path.relpath(os.path.abspath(resolved),
                              os.path.abspath(default_scenery))
    except ValueError:                       # another drive (Windows)
        return ""
    if rel.startswith(os.pardir):
        return ""
    return rel.replace(os.sep, "/")


def _target(target: str, index: _t.Mapping[str, str],
            kinds: dict[str, str | None],
            also_exported: _t.Callable[[], _t.Container[str]] | None) -> str:
    """``target`` when this install provides it as a 3D forest, else
    ``""``; a ``FAMILIES`` key when it provides every member."""
    if target in FAMILIES:
        ok = all(_target(p, index, kinds, also_exported)
                 for p, _h in FAMILIES[target])
        return target if ok else ""
    if not target:
        return ""
    seasonal = (also_exported is not None
                and target.lower() in also_exported())
    phys = resolve_resource(target, None, index)
    if phys is None:
        return target if seasonal else ""
    if phys not in kinds:
        kinds[phys] = for_kind(phys)
    # a seasonal export is a REAL export, which X-Plane prefers to the
    # ``EXPORT_BACKUP`` placeholder the merged index may hold for the
    # name (a third-party library's ``Blank.for``, issue #1710)
    return target if kinds[phys] == "3d" or seasonal else ""


def old_forests(pack_root: str, source: str | _t.Sequence[str],
                index: _t.Mapping[str, str] | None,
                default_scenery: str,
                also_exported: _t.Callable[[], _t.Container[str]] | None = None,
                climate: Climate | _t.Callable[[], Climate | None] | None = None,
                files_of: _t.Callable[[str], _t.Sequence[str]] | None = None
                ) -> tuple[OldForest, ...] | None:
    """THE CHECK.  Every flat forest ``source`` (a dump path, or its rows)
    declares, with its use count and its target; ``()`` when there is
    none.  ``None`` without a library index: a virtual path could not be
    resolved, so nothing is said.  ``also_exported`` answers the
    LOWER-CASED names the index does not carry but a seasonal or
    excluding export provides; asked only for a target the index lacks.
    ``climate`` (or a function answering it, asked only for the pack's
    own and a third-party library's trees) picks their X-Plane 12 species and forests; ``None`` is
    the temperate default.  ``files_of`` answers the files a library may
    draw for a target (its ``SPACING``); without it the index's file."""
    if index is None:
        return None
    clim = _lazy(climate)
    kinds: dict[str, str | None] = {}
    found: list[tuple[str, int, str, str, bool]] = []
    resolved: dict[int, str] = {}
    pack = os.path.abspath(pack_root) + os.sep
    decl = declared_definitions(source)
    for i, path in enumerate(decl["polygon"]):
        p = path.replace("\\", "/").replace(":", "/")
        if not p.lower().endswith(".for"):
            continue
        phys = resolve_resource(p, pack_root, index)
        if phys is None:
            continue
        if phys not in kinds:
            kinds[phys] = for_kind(phys)
        if kinds[phys] != "flat":
            continue
        local = os.path.abspath(phys).startswith(pack)
        if (not local and also_exported is not None
                and p.lower() in also_exported()):
            continue        # a seasonal export (3D) wins over a backup's file
        own = forest_key(phys, default_scenery)     # X-Plane's own file
        if local:
            want = _pt.local_forest_target(phys, clim())
        elif own:
            want = FOREST_MAP.get(own, "")
        else:
            want = library_forest_target(phys, p, clim())
        resolved[i] = phys
        found.append(("polygon", i, path,
                      _target(want, index, kinds, also_exported), local))
    found.extend(_tree_objects(pack_root, decl["object"], index, kinds,
                               also_exported, clim))
    if not found:
        return ()
    uses = count_uses(source, {(k, i) for k, i, *_ in found})
    small = _area.too_small_for(
        source, _cells(found, resolved, files_of or (
            lambda t: [index[t]] if t in index else [])),
        {i: n for (k, i), n in uses.items() if k == "polygon"})
    found = [(k, i, p, "" if k == "polygon" and i in small else t, loc)
             for k, i, p, t, loc in found]
    return tuple(OldForest(i, p, uses[(k, i)], t, loc, k)
                 for k, i, p, t, loc in found)


def _cells(found: _t.Iterable[tuple[str, int, str, str, bool]],
           resolved: _t.Mapping[int, str],
           files_of: _t.Callable[[str], _t.Sequence[str]]
           ) -> dict[int, _area.Cells]:
    """``{polygon definition: (its own SPACING cell, its target's)}`` of
    each one mapped to a forest — not to a planter, whose plant count
    ``pack_trees_density`` keeps — whose target's ``SPACING`` reads."""
    out: dict[int, _area.Cells] = {}
    for kind, i, _path, target, _local in found:
        if kind != "polygon" or not target or target in PLANTERS:
            continue
        spacings = [s for s in map(_density.for_spacing, files_of(target)) if s]
        if spacings:
            own = _density.for_spacing(resolved[i])
            out[i] = (own[0] * own[1] if own else None,
                      min(x * z for x, z in spacings))
    return out


def _lazy(climate: Climate | _t.Callable[[], Climate | None] | None
          ) -> _t.Callable[[], Climate | None]:
    """``climate`` as a function asked at most once."""
    if not callable(climate):
        return lambda: climate
    memo: list[Climate | None] = []

    def ask() -> Climate | None:
        if not memo:
            memo.append(climate())
        return memo[0]
    return ask


def _tree_objects(pack_root: str, paths: _t.Sequence[str],
                  index: _t.Mapping[str, str], kinds: dict[str, str | None],
                  also_exported: _t.Callable[[], _t.Container[str]] | None,
                  clim: _t.Callable[[], Climate | None] = lambda: None
                  ) -> list[tuple[str, int, str, str, bool]]:
    """The pack's own flat tree objects (``pack_trees.flat_trees``), each
    to its family in the climate (``pack_trees.object_family``)."""
    out = []
    for i, path in enumerate(paths):
        p = path.replace("\\", "/").replace(":", "/")
        if not p.lower().endswith(".obj") or _pt.body_base(p) != p:
            continue
        cand = os.path.join(pack_root, p)
        if not os.path.isfile(cand):
            continue                    # a library object is not the pack's
        ft = _pt.flat_trees(cand)
        if ft is not None:
            out.append(("object", i, path,
                        _target(_pt.object_family(ft, clim()), index, kinds,
                                also_exported), True))
    return out


def renames_of(old: _t.Iterable[OldForest]) -> dict[str, str]:
    """``{declared path: 3D target}`` of the mapped ones."""
    return {f.path: f.target for f in old if f.target}


def _rename_definitions(text: str, renames: _t.Mapping[str, str]
                       ) -> tuple[str, int]:
    """THE RENAME (pure): ``text`` with each ``POLYGON_DEF`` whose path is
    a key of ``renames`` pointing at its value.  Returns the text and the
    rows renamed; nothing else changes."""
    if not renames:
        return text, 0
    out: list[str] = []
    n = 0
    for raw in text.splitlines(keepends=True):
        kw, _, rest = raw.partition(" ")
        if kw == "POLYGON_DEF":
            path = rest.strip()
            if path in renames:
                end = raw[len(raw.rstrip("\r\n")):]
                out.append(f"POLYGON_DEF {renames[path]}{end}")
                n += 1
                continue
        out.append(raw)
    return "".join(out), n


def apply_upgrade(edited: str, pristine: str, renames: _t.Mapping[str, str],
                  pack_root: str) -> tuple[str, int]:
    """What the DSF write applies for an accepted upgrade: the forest
    renames (:func:`_rename_definitions`) and the tree objects' rewrite
    (``pack_trees.convert_objects``; a renames key whose target is a
    ``FAMILIES`` key), a planter's polygons at the pack's plant count
    (``pack_trees_density``) and the strips cleared (:func:`clear_strips`).
    Returns the text and the definitions changed."""
    objects = {k: v for k, v in renames.items() if v in FAMILIES}
    forests = {k: v for k, v in renames.items() if v not in FAMILIES}
    text, _thinned = _density.keep_plant_count(edited, forests, pack_root)
    text, n = _rename_definitions(text, forests)
    text, converted, _trees = _pt.convert_objects(text, pristine, objects,
                                                  pack_root)
    if renames:
        text, _cleared = clear_strips(text, set(forests.values()), pack_root)
    return text, n + converted


def clear_strips(text: str, targets: _t.Collection[str], pack_root: str
                 ) -> tuple[str, int]:
    """Every vegetation item taller than grass cleared of the pack's
    runway, safety-area and taxiway strips (``pack_trees_clear``, issue
    #1920; owner RULINGS 2026-11-06d (8): "Yes remove tall items in
    restricted areas"): every ``.for`` definition the DSF declares — the
    upgrade's targets and the pack's own kept files alike — except a
    planter no taller than ``pack_trees_map.GRASS_M`` and a pack file
    whose tallest tree is no taller (:func:`_tall_forest`).  ``targets``
    is kept for the callers; every definition is judged.  Returns the
    text and the polygons changed."""
    del targets
    defs = declared_definitions(text.splitlines())["polygon"]
    tree_defs = {i for i, p in enumerate(defs) if _tall_forest(p, pack_root)}
    if not tree_defs:
        return text, 0
    return _clear.clear_trees(text, tree_defs, _clear.clear_areas(pack_root))


def _tall_forest(path: str, pack_root: str) -> bool:
    """A ``.for`` that may draw above :data:`GRASS_M`: a library forest
    that is not a grass planter, or a pack file whose tallest tree is
    taller (an unreadable one counts as tall)."""
    if not path.lower().endswith(".for"):
        return False
    if path in PLANTERS:
        return PLANTERS[path][0] > GRASS_M
    local = os.path.join(pack_root, path.replace("\\", "/").replace(":", "/"))
    if not os.path.isfile(local):
        return True
    top = _pt.for_top_m(local)
    return top is None or top > GRASS_M


def decision_key(pristine_sha256: str, renames: _t.Mapping[str, str]) -> str:
    """What an accepted upgrade is keyed to: the PRISTINE DSF content and
    the set of renames.  A pack update is a different key."""
    h = hashlib.sha256(pristine_sha256.encode("ascii", "replace"))
    for old, new in sorted(renames.items()):
        h.update(f"\n{old}\t{new}".encode("utf-8", "surrogateescape"))
    return h.hexdigest()


def record(pristine_sha256: str, renames: _t.Mapping[str, str], renamed: int,
           time: str, version: int | None = None) -> dict[str, _t.Any]:
    """The :data:`RECORD_KEY` entry of ``o4_placement_provenance.json``:
    every definition changed, from what, to what.  ``version`` is the
    rules the renames were computed under: :data:`UPGRADE_VERSION` for a
    fresh recompute, the record's own when a write only re-applies it."""
    return {"accepted": True, "time": time,
            "version": UPGRADE_VERSION if version is None else int(version),
            "key": decision_key(pristine_sha256, renames),
            "pristine_sha256": pristine_sha256,
            "renamed": int(renamed),
            "renames": [{"path": k, "target": v}
                        for k, v in sorted(renames.items())]}


def recorded(entry: _t.Mapping[str, _t.Any] | None,
             pristine_sha256: str) -> dict[str, str]:
    """The upgrade the user accepted for THIS pristine DSF, read back from
    :func:`record`'s row; ``{}`` when none is recorded, when it belongs to
    another pristine file, or when the row no longer reads as written."""
    row = (entry or {}).get(RECORD_KEY)
    if not (isinstance(row, dict) and row.get("accepted") is True
            and row.get("pristine_sha256") == pristine_sha256):
        return {}
    try:
        renames = {str(r["path"]): str(r["target"])
                   for r in row.get("renames") or ()}
    except (KeyError, TypeError):
        return {}
    return renames if row.get("key") == decision_key(pristine_sha256,
                                                     renames) else {}


def recorded_version(entry: _t.Mapping[str, _t.Any] | None) -> int:
    """The :data:`UPGRADE_VERSION` a recorded upgrade was written under
    (1 for a record from before the field)."""
    row = (entry or {}).get(RECORD_KEY)
    v = row.get("version", 1) if isinstance(row, dict) else 1
    return v if isinstance(v, int) else 1


#: the reason a converted tree object's rows are left out of the object plan
CONVERTED_SKIP = "converted to X-Plane 12 3D trees by the recorded upgrade (#1710)"


def converted_objects(dsf_path: str) -> frozenset[str]:
    """The pack's own flat tree OBJECTS the upgrade recorded beside
    ``dsf_path`` turns into point forests (the renames whose target is a
    ``FAMILIES`` species): the DSF write drops every row of them and every
    body cut of them (``pack_trees.convert_objects``), so the object stage
    has nothing to seat there.  Empty with no backup or no accepted record
    for it — what ``dsf_write.write_pack`` re-applies, read the same way."""
    from ..model.placement import BACKUP_SUFFIX
    from . import backup_state as _bs
    from .file_hash import sha256_file_or_none
    sha = sha256_file_or_none(dsf_path + BACKUP_SUFFIX)
    if not sha:
        return frozenset()
    entry = _bs.dsf_entry(_bs.read_record(dsf_path), os.path.basename(dsf_path))
    return frozenset(p for p, t in recorded(entry, sha).items() if t in FAMILIES)


def without_converted(plan: _t.Any, converted: _t.AbstractSet[str]) -> _t.Any:
    """The rebake ``plan`` (``model.rebake.RebakePlan``) without the
    members whose resource is in ``converted`` (:func:`converted_objects`),
    each resource listed in ``skipped`` (:data:`CONVERTED_SKIP`).  MMUN's
    Cancun pack: two flat tree objects the write turns into 43,036 forest
    points were cut into 3,840 body files no DSF row named."""
    if not converted:
        return plan
    norm = {p.replace("\\", "/") for p in converted}
    units, gone = [], set()
    for u in plan.units:
        out = [m.resource.replace("\\", "/") in norm for m in u.members]
        keep = tuple(m for m, o in zip(u.members, out, strict=True) if not o)
        gone.update(m.resource for m, o in zip(u.members, out, strict=True) if o)
        if keep:
            units.append(u if len(keep) == len(u.members)
                         else _dc.replace(u, members=keep))
    if not gone:
        return plan
    skipped = dict(plan.skipped)
    for r in gone:
        skipped.setdefault(r, CONVERTED_SKIP)
    return _dc.replace(plan, units=tuple(units),
                       skipped=tuple(sorted(skipped.items())))


def summary(old: _t.Sequence[OldForest]) -> dict[str, _t.Any]:
    """The counts and names the ``PackOldForests`` event carries."""
    mapped = [f for f in old if f.target]
    unmapped = [f for f in old if not f.target]
    return {"total": len(old), "mapped": len(mapped),
            "uses": sum(f.uses for f in mapped),
            "first_paths": [f.path for f in mapped[:FIRST_PATHS]],
            "unmapped": len(unmapped),
            "first_unmapped": [f.path for f in unmapped[:FIRST_PATHS]]}


def log_line(pack: str, old: _t.Sequence[OldForest]) -> str:
    """The engine log line for a pack that declares flat forests."""
    s = summary(old)
    line = (f"[pack] {pack}: {s['total']} old flat (X-Plane 11) tree "
            f"or forest definition(s); {s['mapped']} have an X-Plane 12 3D equivalent "
            f"({s['uses']} use(s))")
    if s["unmapped"]:
        line += (f", {s['unmapped']} have none and stay as they are "
                 f"— first: {s['first_unmapped'][0]}")
    return line


def target_lines(old: _t.Sequence[OldForest], climate: Climate | None
                 ) -> list[str]:
    """The build log's account of every flat definition (issues #1965,
    #2300): the climate the pack's own and the libraries' trees were
    chosen for, and each definition's X-Plane 12 target (``kept`` = its
    own file stays)."""
    if not old:
        return []
    c = climate
    out = [f"climate {c.tag} (from {c.source})" if c is not None
           else "climate: temperate default (none read)"]
    return out + [f"{f.path} -> {f.target or 'kept'}" for f in old]
