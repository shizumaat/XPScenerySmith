"""Which build steps of a tile can be REUSED as they are (#615).

Owner 2026-10-12: a rebuild whose only change is the texture mode or the
imagery should not rebuild the vector data, the airport patches or the
mesh — "just the DSF".  Each of the three steps before the scenery-file
step (``vector``, ``mesh``, ``masks``) therefore records the inputs it
was built from and the files it wrote; the next build skips the step,
by name, when both are as recorded.

WHAT A STEP'S INPUTS ARE.  The settings it reads — the step's own list in
``O4_Cfg_Vars`` (``list_vector_vars`` / ``list_mesh_vars`` /
``list_mask_vars``) plus ``custom_dem`` / ``fill_nodata``, and the
app-level settings that choose its data — the
digest of the code the step runs through (``O4_Step_Code``), the auto-patch
configuration digest, and what the step before it HANDS ON (#837): the
CONTENT of the files it wrote and the inputs it read, its own code left
out.  The vector step adds the data it read that can change without a
setting: the tile's OSM cache files, its cached airport elevation
insets, the pack order and state ``scenery_packs.ini`` gives (its
content, the tile's own pack left out), and for each airport patch the
apt.dat / CIFP files its own freshness stamp names and its pack DSFs as
the build's INPUT — the pristine pack, never the file the mesh step's
object stage rewrote: a file a build wrote must not make that build's own
earlier steps stale.  None of the texture settings (``list_dsf_vars``, the imagery
source, zoom and zone list) is an input of any of the three — they are
read only by the scenery-file step (``O4_DSF_Utils``,
``O4_Imagery_Utils``, ``O4_Airport_Fade_Masks``,
``O4_Default_Terrain_Map``).  The one exception is ``ratio_water``,
which the masks step reads to pick its inland-water grey level, so it is
an input of the masks step.

EARLY CUTOFF (#837).  A step's ``previous`` is the predecessor's output
CONTENT (``provenance.content_identity_list``: path, size, sha256 — an
airport patch read without the stamps that only name the run that wrote
it, ``provenance.PER_RUN_STAMP_KEYS``) together with the predecessor's
own inputs minus its code digest.  A vector step that reran because its
code changed and wrote the same bytes leaves the mesh and the masks
reusable: no code a step's output depends on can change without changing
that step's own code key or the content its predecessor wrote.  The
predecessor's inputs stay in the chain because a later step reads some
of them directly (the mesh bakes the elevation insets the vector step
keys on).  Outputs are identified by content: a file whose path, size
and mtime are as recorded is not read again (the hit path costs stats);
any other is digested, so a touched file with the same bytes is no
change.  The vector step's outputs include the sidecars the mesh step
reads beside the .node/.poly (#1377): ``o4_levelled_roads.json`` and the
object-anchor worklist, the latter read without the ``dsf_mtime`` the
object stage's own pack rewrite moves.

A STEP'S RECORD COUNTS WHEN THE STEP ENDS (#838, owner RULINGS
2026-10-17a Q3).  A step that ran and succeeded writes its record at once
(:func:`record`): its outputs are on disk and are a function of its
inputs whatever happens later, so a build stopped at any later point
resumes from the first step that did not finish.  The rules that make
that safe:

- a step that starts running discards its own record first
  (:func:`forget_from`), so a step stopped half-way leaves none — its
  files may be half rewritten;
- a later step's record stays, and is reused only when its own files are
  as it recorded them and its predecessor's record hands on what it was
  built from (early cutoff above) — the ``previous`` chain carries each
  predecessor's inputs, so no step chains onto a record of another lineage;
- the mesh step's record lists, as its outputs, the pack DSFs its object
  stage rewrote (``pack_dsfs``, journalled).  A Stop puts those packs back
  (``O4_Stopped_Build``), which changes their content: the next build
  reuses the mesh (its file is a function of the vector step's) and runs
  the OBJECT STAGE over it (:func:`object_stage_stale`); a pack the user
  replaced reruns the vector step, whose input is the pristine pack
  (``provenance.pack_dsf_input_identity``);
- the mesh step HANDS OFF its object stage (#1901, ``O4_Step_Code.
  HANDED_OFF``): the mesh step's code key leaves the object stage out,
  its record holds the object stage's own code digest
  (``O4_Object_Stage_Code``) instead, and a mesh step reused under a
  changed one has the object stage run over it — a change to the pack
  writer re-seats the objects in seconds and rebuilds no mesh
  (:func:`object_stage_stale`; the session re-cuts the record after).
  What the mesh step hands on leaves its pack DSFs out
  (:func:`_handed_on`): no later step reads them, so that re-run leaves
  the masks reusable;
- while the object stage still runs BESIDE the masks and imagery steps
  (#1264, ``O4_Object_Stage_Beside``) the mesh step's record names
  neither its pack DSFs nor the stage's code (a build that dies first
  runs the stage again over the reused mesh); the join cuts it again;
- the record file is replaced whole (temporary file + ``os.replace``): a
  process killed while writing it leaves the record as it was, and one
  that cannot be read reads as no record.

A RECORD A TILE BUNDLE LAID DOWN (#1699 phase 1).  A tile bundle carries
a built tile's mesh and masks to a machine that never downloaded the
tile's OpenStreetMap data or elevation.  Its importer writes the vector
step's record with :func:`adopt_bundle_record`: every input key as THIS
machine reads it (settings, code, packs, ``scenery_packs.ini``), except
:data:`BUNDLE_TRUSTED_KEYS` — the data inputs, whose recorded hashes the
bundle vouches for — and, as outputs, everything except
:func:`bundle_absent_outputs` (the mesh step's own inputs, which the
bundle does not carry).  :func:`stale_reason` then reads that record
like any other with those keys and files left out, so the mesh and the
masks the bundle laid down are reused, and any change this machine owns
(a patch edit, a pack update, a setting, the code) still reruns the step.

``O4_STEP_REUSE=0`` turns reuse off (every selected step runs).

Never raises: a record that cannot be read or written means "run the
step", the behaviour before this module existed.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import urllib.parse

import O4_File_Names as FNAMES

__all__ = ["REUSABLE_STEPS", "BUNDLE_TRUSTED_KEYS", "stale_reason",
           "predicted_reuse", "record", "forget_from", "reused_label",
           "edit_only_changes", "committed_entry", "adopt_bundle_record",
           "bundle_absent_outputs", "live_settings", "code_identity",
           "object_stage_stale", "terrain_cut_ids"]

# 2026-10-14: pack DSFs keyed as the build's input and scenery_packs.ini
# by content (#615 self-invalidation); a 2026-10-13 record reads as none.
# 2026-10-18: ``code`` is the step's own closure digest (#836).
# 2026-10-18b: outputs by content, ``previous`` = what the predecessor
# hands on (#837); a 2026-10-18 record reads as none — reruns once.
# 2026-10-26: the vector step's outputs add the sidecars the mesh step
# reads (#1377); a 2026-10-18b record reads as none — reruns once.
# 2026-10-26b: and the z-provenance log (O4_ZProv, #1323).
SCHEMA = "2026-10-26b"

#: the steps whose output can be reused, in build order
REUSABLE_STEPS = ("vector", "mesh", "masks")

#: The vector step's input keys a tile bundle's record VOUCHES FOR (#1699):
#: the OpenStreetMap files and the airport elevation insets the receiving
#: machine never downloaded.  Everything else it checks itself.
BUNDLE_TRUSTED_KEYS = ("osm", "insets")

#: app-level settings that choose the data the vector step reads
_VECTOR_APP_VARS = ("osm_regional_extracts", "base_elevation_source",
                    "custom_scenery_dir", "auto_patch_boundary",
                    "cifp_data_path")


def _record_path(tile) -> str:
    return FNAMES.step_record_file(tile.build_dir, tile.lat, tile.lon)


def _identity(paths) -> str:
    from auto_patch import provenance
    return provenance.identity_list(paths)


def _content(paths) -> str:
    """The data files a step read, by CONTENT (#2050, owner RULINGS
    2026-11-13o): a refresh that rewrites the tile's OSM caches or its
    insets with the same bytes keeps the step."""
    from auto_patch import provenance
    return provenance.content_list_identity(paths)


#: The input keys named by content since #2050, and the files each reads
#: (``osm_files``: the vector step's recorded list).  A record cut before
#: carries their stat identity (path+size+mtime), which still matches
#: while the files are as they were (:func:`_legacy_equal`) — the change
#: of key alone reruns no step.
_CONTENT_KEYS = {
    "osm": lambda tile, osm_files: (_osm_files(tile) if osm_files is None
                                    else osm_files),
    "insets": lambda tile, _osm_files_: _inset_files(tile),
}


def _legacy_equal(tile, key: str, recorded, osm_files) -> bool:
    """True when ``recorded`` is the pre-#2050 stat identity of the very
    files ``key`` names now."""
    files = _CONTENT_KEYS.get(key)
    return files is not None and recorded == _identity(files(tile, osm_files))


def _read(tile) -> dict:
    try:
        with open(_record_path(tile), encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError):
        return {}
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        return {}
    return _follow_moves(tile, doc)


def _moved_row(row, tile, folder: str):
    """``row`` with its path where the tile's accessors now name it, or
    ``None`` when it did not move: a file recorded in the tile folder that
    is read from the rebuild cache now (``FNAMES.rebuild_path``)."""
    if not row or not isinstance(row[0], str):
        return None
    path = row[0]
    if FNAMES.path_key(os.path.dirname(path)) != folder:
        return None
    now = FNAMES.rebuild_path(tile.build_dir, tile.lat, tile.lon,
                              os.path.basename(path))
    return [now] + list(row[1:]) if now != path else None


def _follow_moves(tile, doc: dict) -> dict:
    """The record as it reads after the tile's rebuild data moved into its
    rebuild cache (owner RULINGS 2026-11-10d (4), ``O4_Rebuild_Cache``):
    the output rows follow the files (a file recorded missing too) and
    each digest cut from them is cut again, so a step whose record was
    current stays reusable and a stale one stays stale.  The record on
    disk takes the new paths at its next write."""
    committed = doc.get("committed") or {}
    if not committed or FNAMES.rebuild_dir(
            tile.build_dir, tile.lat, tile.lon) is None:
        return doc
    folder = FNAMES.path_key(tile.build_dir)
    out, moved = {}, False
    handed_before = handed_after = None
    for step in REUSABLE_STEPS:
        entry = committed.get(step)
        if not entry:
            handed_before = handed_after = None
            continue
        entry = dict(entry)
        handed = _handed_on(entry)
        rows = [list(row) for row in entry.get("outputs") or ()]
        current = _outputs_digest(rows) == entry.get("outputs_digest")
        for index, row in enumerate(rows):
            new = _moved_row(row, tile, folder)
            if new is not None:
                rows[index], moved = new, True
        entry["outputs"] = rows
        if current:
            entry["outputs_digest"] = _outputs_digest(rows)
        inputs = dict(entry.get("inputs") or {})
        if handed_before is not None and inputs.get("previous") == \
                handed_before:
            inputs["previous"] = handed_after
            entry.update(inputs=inputs, digest=_digest(inputs))
        out[step] = entry
        handed_before, handed_after = handed, _handed_on(entry)
    return dict(doc, committed=out) if moved else doc


def _write(tile, doc: dict) -> None:
    if not tile.build_dir or not os.path.isdir(tile.build_dir):
        return                      # no build directory: nothing to stamp
    path = _record_path(tile)
    doc = dict(doc, schema=SCHEMA)
    try:
        temporary = path + ".tmp"
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(doc, handle, indent=1, sort_keys=True)
        os.replace(temporary, path)
    except OSError:
        pass


def _setting(tile, name):
    """A setting's live value: the tile's, else the app's module global."""
    if hasattr(tile, name):
        return getattr(tile, name)
    try:
        import O4_Cfg_Vars as CFGVARS
        import O4_Config_Utils as CFG
        module = CFGVARS.cfg_vars.get(name, {}).get("module")
        holder = getattr(CFG, module) if module else CFG
        return getattr(holder, name, None)
    except Exception:
        return None


def _step_settings(step: str) -> tuple:
    import O4_Cfg_Vars as CFGVARS
    own = {"vector": CFGVARS.list_vector_vars,
           "mesh": CFGVARS.list_mesh_vars,
           # ratio_water: the masks step's inland-water grey level.
           "masks": CFGVARS.list_mask_vars + ["ratio_water"]}[step]
    names = list(own) + list(CFGVARS.list_other_vars)
    if step == "vector":
        names += list(_VECTOR_APP_VARS)
    return tuple(names)


def live_settings(tile, step: str) -> dict:
    """The settings ``step``'s key reads, as recorded (``repr`` of each
    live value) — the tile bundle's mesh profile is made of them."""
    return {name: repr(_setting(tile, name)) for name in _step_settings(step)}


def _patch_files(tile) -> list:
    return sorted(glob.glob(os.path.join(
        FNAMES.patch_dir(tile.lat, tile.lon), "*.osm")))


def _stamped_paths(value: str) -> list:
    """The file paths an ``identity_list`` stamp names."""
    paths = []
    for item in str(value or "").split(";"):
        head = item.split("|", 1)[0]
        if head and head not in ("none", "?"):
            paths.append(urllib.parse.unquote(head))
    return paths


def _patch_inputs(tile) -> dict:
    """For each airport patch, the identity of the apt.dat and CIFP files
    its own freshness stamp names, and of its pack DSFs AS THE BUILD'S
    INPUT.

    The mesh step's object stage REWRITES those pack DSFs after this
    record is cut, so their live identity never matches at the next build
    (#615, app 1.0.391: every OTHH rebuild reran the vector step).  The
    input is the pack as installed — ``provenance.pack_dsf_identity_list``,
    the rule the patch freshness gate already uses for the same reason:
    the pristine backup's size+mtime when the live file is this app's
    own write, the live file's when the user replaced the pack."""
    from auto_patch import provenance
    from auto_patch.build_support import read_patch_source
    inputs = {}
    for patch in _patch_files(tile):
        meta = read_patch_source(patch) or {}
        fresh = meta.get("freshness") or {}
        named = [meta.get("apt_dat"), meta.get("apt_dat_borrowed")]
        named += _stamped_paths(fresh.get("o4_cifp"))
        inputs[os.path.basename(patch)] = {
            "files": _identity([p for p in named if p]),
            "pack_dsfs": provenance.pack_dsf_identity_list(
                _stamped_paths(fresh.get("o4_dsf")))}
    return inputs


def _scenery_packs_state(tile, known=None):
    """What the vector step reads from ``scenery_packs.ini``: the enabled
    packs in order and the disabled ones THIS TILE CAN READ
    (``O4_Step_Packs``) — not the file's size and mtime, which the app's
    own pack reconcile and X-Plane's launch rewrite with nothing changed
    for this tile.  The tile's own pack (the folder this build writes,
    which the app lists when it installs it) is left out: the build's own
    install must not make its earlier steps stale.  ``known``: the value a
    record holds."""
    import O4_Step_Packs as STEPPACKS
    own = {FNAMES.tile_dir(tile.lat, tile.lon),
           os.path.basename(os.path.normpath(str(tile.build_dir or "")))}
    return STEPPACKS.rows(str(_setting(tile, "custom_scenery_dir") or ""),
                          tile.lat, tile.lon, own, known)


#: ``{sidecar path: ((mtime_ns, size), what the vector step reads of it)}``
_SIDECARS: dict = {}


def _sidecar_rows(path: str) -> str:
    """The digest of what the vector step reads from one patch sidecar
    (``O4_Vector_Map.road_bridge_deck_pins`` / ``road_join_yield_pins``);
    ``""`` when it states neither (or cannot be read: the step skips it)."""
    try:
        stat = os.stat(path)
        stamp = (stat.st_mtime_ns, stat.st_size)
        held = _SIDECARS.get(path)
        if held is None or held[0] != stamp:
            with open(path, encoding="utf-8") as handle:
                doc = json.load(handle)
            read = {key: doc.get(key) for key in
                    ("road_bridge_decks", "road_join_yield") if doc.get(key)}
            held = _SIDECARS[path] = (stamp, _digest(read) if read else "")
        return held[1]
    except (OSError, ValueError, AttributeError):
        return ""


def _patch_sidecars(tile) -> dict:
    """The patch sidecars the vector step reads, by what it reads of them."""
    rows = {os.path.basename(path): _sidecar_rows(path)
            for path in glob.glob(os.path.join(glob.escape(
                FNAMES.patch_dir(tile.lat, tile.lon)), "*.patch.osm.axes.json"))}
    return {name: digest for name, digest in sorted(rows.items()) if digest}


def _osm_files(tile) -> list:
    folder = FNAMES.osm_dir(tile.lat, tile.lon)
    try:
        return sorted(os.path.join(folder, name) for name in os.listdir(folder)
                      if not name.endswith((".tmp", ".part", ".lock")))
    except OSError:
        return []


def _inset_files(tile) -> list:
    """The airport elevation insets cached for the tile — a neighbour's
    build can add one, and the vector and mesh steps both bake them."""
    import O4_Airport_Elevation_Insets as INSETS
    return INSETS.list_cached_inset_dems(tile.lat, tile.lon)


def _inset_cifp_files(tile) -> list:
    """The CIFP files the inset threshold correction reads (#2089): a new
    AIRAC cycle can move a threshold and so the corrected ground."""
    import O4_Airport_Elevation_Insets as INSETS
    return INSETS.inset_cifp_files(tile)


#: Input keys added after records were cut: a record without one reads as
#: equal (owner RULINGS 2026-11-13o -- a new key alone reruns no step).
_KEYS_EQUAL_WHEN_ABSENT = ("inset_cifp", "patch_sidecars")

#: Input keys a step does not hand on: what it did with them is in its
#: output files, and no later step reads them.
_NOT_HANDED_ON = ("code", "patch_sidecars")


def _terrain_cut(tile) -> list:
    """The terrain models whose ground the vector step cuts (owner RULINGS
    2026-11-13k): hiding one in "Hide terrain objects", or showing it
    again, re-runs the cut -- and (#2077 2.6) each record's CONTENT, its
    zero, fill and zero plane, so a re-seated composite re-runs it too;
    and every perimeter record the grade reads (RULINGS 2026-11-25m)."""
    from auto_patch import terrain_cut_stage
    out = []
    for r in terrain_cut_stage.cut_records(FNAMES.patch_dir(tile.lat, tile.lon)):
        body = json.dumps({"elevation": r.get("elevation"), "cut": r.get("cut")},
                          sort_keys=True, default=str)
        out.append(f"{r.get('id')}:{hashlib.sha256(body.encode('utf-8')).hexdigest()[:16]}")
    # RULINGS 2026-11-25m (2): a group's perimeter our ground is graded to
    for r in terrain_cut_stage.perimeter_records(FNAMES.patch_dir(tile.lat, tile.lon)):
        body = json.dumps(r, sort_keys=True, default=str)
        out.append(f"perimeter:{r.get('icao')}:{r.get('row')}:"
                   f"{hashlib.sha256(body.encode('utf-8')).hexdigest()[:16]}")
    return sorted(out)


def terrain_cut_ids(rows) -> list:
    """The terrain models a record's :func:`_terrain_cut` rows name, sorted
    (the perimeter rows name none)."""
    return sorted(row.rpartition(":")[0] for row in rows or ()
                  if not row.startswith("perimeter:"))


# Keys a record written by an older engine may hold that are no longer
# part of a step's key: ``engine`` (the engine version, #1248 — a release
# that leaves a step's code alone must not rebuild it; the ``code``
# digest already covers a change).  Compared without them, so such a
# record is still reused.
_RETIRED_KEYS = ("engine",)


def code_identity(step: str) -> dict:
    """The engine half of ``step``'s key: the digest of the code ``step``
    runs through (``O4_Step_Code``, #836 — the step's own import closure
    and the law tables, not the whole tree; the whole-tree digest only
    when the step's cannot be had), and the auto-patch configuration.
    Not the engine version (#1248): ``code`` already changes with it."""
    import O4_Step_Code as STEPCODE
    from auto_patch import provenance, provenance_code
    return {"code": STEPCODE.step_digest(step) or provenance_code.code_digest(),
            "auto_patch_cfg": provenance.config_digest()}


def _inputs(tile, step: str, previous_digest: str, osm_files=None,
            known=None) -> dict:
    """``osm_files``: the OSM cache files the vector step found when it
    ran (None: list them now).  A file a LATER step fetched into the
    folder (the masks step's reef and tidal-flat layers) is not one the
    vector step read, and does not make it stale.  ``known``: the inputs
    of the record these are compared with."""
    inputs = {"step": step, "previous": previous_digest,
              "settings": live_settings(tile, step)}
    inputs.update(code_identity(step))
    if step == "vector":
        inputs["osm"] = _content(_CONTENT_KEYS["osm"](tile, osm_files))
        inputs["scenery_packs"] = _scenery_packs_state(
            tile, (known or {}).get("scenery_packs"))
        inputs["patch_sidecars"] = _patch_sidecars(tile)
        inputs["patches"] = _patch_inputs(tile)
        inputs["insets"] = _content(_CONTENT_KEYS["insets"](tile, osm_files))
        inputs["terrain_cut"] = _terrain_cut(tile)
        inputs["inset_cifp"] = _content(_inset_cifp_files(tile))
        # #2358: the rocks' mesh points are cut to the triangle cap.
        if os.path.exists(FNAMES.rock_heights_file(tile)):
            inputs["rock_points"] = repr(_setting(tile, "limit_tris"))
        # #2179: how each airport uses its custom patch decides which
        # patches the mesh applies.  Keyed only when a choice is recorded,
        # so a tile without one keeps its earlier record.
        import O4_Custom_Patch_Use as CUSTOM_USE
        use = CUSTOM_USE.read(FNAMES.patch_dir(tile.lat, tile.lon))
        if use:
            inputs["custom_patch_use"] = use
    if step == "masks":
        # #2265: only a band from a provider with a declared source
        # revision is keyed; every other tile's record stays valid.
        import O4_Bathymetry_Band as BATHYBAND
        band_source = BATHYBAND.masks_source_state(tile)
        if band_source is not None:
            inputs["band_source"] = band_source
    return inputs


def _digest(inputs: dict) -> str:
    text = json.dumps(inputs, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _journalled_dsfs(tile) -> list:
    try:
        from auto_patch_v2.airport import pack_journal
        return pack_journal.journalled_dsfs(
            tile.build_dir, FNAMES.short_latlon(tile.lat, tile.lon))
    except Exception:
        return []


def _worklist_path(tile) -> str:
    from auto_patch import post_mesh
    return post_mesh.object_anchor_worklist_path(tile)


def _output_files(tile, step: str, pack_dsfs=()) -> list:
    if step == "vector":
        # The sidecars the vector step writes for the mesh step to read
        # (#1377): the levelled roads the bank blend keeps off, and the
        # object-anchor worklist the object stage seats from.  A changed
        # sidecar under an unchanged .node/.poly is a changed input of
        # the mesh step.  (``o4_unpatched_airports.json`` is not one: no
        # mesh code reads it, and the masks step writes it too.)  And the
        # z-provenance log a height-only patch edit replays (#1323).
        import O4_Patch_Voids as PATCH_VOIDS
        import O4_ZProv as ZPROV
        node_file = FNAMES.input_node_file(tile)
        files = [node_file, FNAMES.input_poly_file(tile),
                 PATCH_VOIDS.sidecar_path(FNAMES.input_poly_file(tile)),
                 FNAMES.apt_file(tile), FNAMES.alt_file(tile),
                 FNAMES.alt_unfill_file(tile),
                 ZPROV.zprov_file(node_file),
                 FNAMES.levelled_roads_file(tile.build_dir, tile.lat,
                                            tile.lon)]
        # #2358: only a tile that draws a coast rock has one
        files += [path for path in (FNAMES.rock_heights_file(tile),)
                  if os.path.exists(path)]
        files += _patch_files(tile)
    elif step == "mesh":
        # The pack DSFs the mesh step's object stage rewrote: a pack put
        # back or reinstalled since needs the objects seated again.
        files = [FNAMES.mesh_file(tile.build_dir, tile.lat, tile.lon)]
        files += list(pack_dsfs)
    else:
        folder = FNAMES.mask_dir(tile.lat, tile.lon)
        try:
            files = [os.path.join(folder, n) for n in os.listdir(folder)]
        except OSError:
            files = []
    return files


#: Worklist keys that name the run, not the content: an entry's
#: ``dsf_mtime`` is the live pack DSF's, which the mesh step's object
#: stage rewrites, and the object stage reads the current DSF regardless
#: (``post_mesh`` module doc, amendment A5).
_WORKLIST_PER_RUN_KEYS = ("dsf_mtime",)


def _worklist_row(path: str, known=()) -> list:
    """The worklist's ``content_identity_list`` row, its content read
    without :data:`_WORKLIST_PER_RUN_KEYS` (and its size that of what is
    hashed): a vector step that reran after the object stage rewrote a
    pack writes the same worklist."""
    from auto_patch import provenance
    recorded = {row[0]: row for row in known or ()
                if isinstance(row, (list, tuple)) and len(row) == 4}
    try:
        stat = os.stat(path)
        row = recorded.get(path)
        if row and row[2] == stat.st_mtime_ns and row[3] != "missing":
            return list(row)
        with open(path, encoding="utf-8") as handle:
            doc = json.load(handle)
    except ValueError:
        return provenance.content_identity_list([path])[0]
    except OSError:
        return [path, -1, -1, "missing"]
    if isinstance(doc, dict):
        doc = dict(doc, airports=[
            {k: v for k, v in entry.items()
             if k not in _WORKLIST_PER_RUN_KEYS}
            if isinstance(entry, dict) else entry
            for entry in doc.get("airports") or ()])
    text = json.dumps(doc, sort_keys=True).encode("utf-8")
    return [path, len(text), stat.st_mtime_ns,
            hashlib.sha256(text).hexdigest()]


def _outputs(tile, step: str, pack_dsfs=(), known=(), excused=()) -> list:
    """``step``'s output files by content; ``known``: the rows recorded
    for them, whose digests a file with an unchanged stat keeps;
    ``excused``: files left out (a bundle record's, :func:`_excused`)."""
    from auto_patch import provenance
    files = [f for f in _output_files(tile, step, pack_dsfs)
             if f not in excused]
    rows = provenance.content_identity_list(files, known)
    if step == "vector":
        rows.append(_worklist_row(_worklist_path(tile), known))
    return rows


def bundle_absent_outputs(tile) -> tuple:
    """The vector step's outputs a tile bundle does NOT carry: the inputs
    of the mesh step's triangulation (the ``.node`` / ``.poly`` / ``.alt``
    — 464 MB of elevation grid on one tile — the z-provenance log and the
    levelled-roads sidecar).  Only a mesh step reads them, and a bundle's
    mesh step is already done."""
    import O4_Patch_Voids as PATCH_VOIDS
    import O4_ZProv as ZPROV
    node_file = FNAMES.input_node_file(tile)
    return (node_file, FNAMES.input_poly_file(tile),
            PATCH_VOIDS.sidecar_path(FNAMES.input_poly_file(tile)),
            FNAMES.alt_file(tile),
            FNAMES.alt_unfill_file(tile), ZPROV.zprov_file(node_file),
            FNAMES.rock_heights_file(tile),
            FNAMES.levelled_roads_file(tile.build_dir, tile.lat, tile.lon))


def _excused(tile, entry: dict) -> tuple:
    """The output files a record leaves out: a bundle record's
    :func:`bundle_absent_outputs`, else none."""
    return bundle_absent_outputs(tile) if entry.get("bundle") else ()


def _trusted(entry: dict) -> tuple:
    """The input keys a record's bundle vouches for (none for a record
    this machine wrote by running the step)."""
    bundle = entry.get("bundle") or {}
    return tuple(bundle.get("trusted") or ())


def _outputs_digest(rows) -> str:
    from auto_patch import provenance
    return provenance.content_identity_digest(rows)


def _handed_on(entry: dict) -> str:
    """What a step hands the next one: its output content and its inputs
    without :data:`_NOT_HANDED_ON` (a change of code reaches the next step
    only through the files it writes).  The pack DSFs the mesh step's object
    stage rewrote are left out (#1901): no later step reads them."""
    inputs = {k: v for k, v in (entry.get("inputs") or {}).items()
              if k not in _NOT_HANDED_ON}
    return _digest({"outputs": _handed_outputs_digest(entry),
                    "inputs": inputs})


def _handed_outputs_digest(entry: dict) -> str:
    """The digest of ``entry``'s output rows less its ``pack_dsfs`` — the
    recorded ``outputs_digest`` itself when it has none, so a record
    without pack writes hands on what it always did."""
    packs = set(entry.get("pack_dsfs") or ())
    if not packs:
        return entry.get("outputs_digest")
    return _outputs_digest([row for row in entry.get("outputs") or ()
                            if row and row[0] not in packs])


def _object_stage_beside(tile) -> bool:
    """The tile's object stage still runs beside its steps; the record is
    then cut again when it is joined (``O4_Object_Stage_Beside``)."""
    import O4_Object_Stage_Beside as BESIDE
    if not BESIDE.pending(tile):
        return False
    BESIDE.recut_when_done(tile, lambda: record(tile, "mesh"))
    return True


def _object_stage_code() -> "str | None":
    """The object stage's own code digest (``O4_Object_Stage_Code``)."""
    import O4_Object_Stage_Code as OBJCODE
    return OBJCODE.runtime_digest()


def object_stage_stale(tile) -> str | None:
    """Over a REUSED mesh step (#1901): None when the object stage's code
    is the one the mesh step's record was cut under, the packs it wrote
    are as it left them and its last run fitted every airport's objects
    (#2186), else why it must run again —
    its own per-airport reuse (``object_stage_reuse``) then decides
    airport by airport.  Never raises (an unreadable record means
    "run it")."""
    try:
        entry = committed_entry(tile, "mesh")
        live = _object_stage_code()
        if live is None:
            return "the object stage has no code identity"
        if entry.get("object_code") != live:
            return "the object stage's code changed"
        # a Stop put the packs back, or a pack was installed again
        from auto_patch import provenance
        packs = list(entry.get("pack_dsfs") or ())
        known = [row for row in entry.get("outputs") or ()
                 if row and row[0] in set(packs)]
        if provenance.content_identity_digest(
                provenance.content_identity_list(packs, known)) != \
                provenance.content_identity_digest(known):
            return "a pack it wrote was put back or changed"
        # #2186: a run that left objects unfitted is not done — its
        # warning says "build the tile again", so the next build must
        import O4_Object_Stage as OBJECT_STAGE
        return OBJECT_STAGE.failed_last_run(tile)
    except Exception as error:
        return "its record could not be checked (%s)" % (error,)


def _previous_digest(doc: dict, step: str) -> str:
    """The predecessor's :func:`_handed_on`: its record — this build's
    when it ran in this build (:func:`record` at its end), else the one
    it was reused on or, when it was not planned, the last one written."""
    index = REUSABLE_STEPS.index(step)
    if index == 0:
        return ""
    entry = (doc.get("committed") or {}).get(REUSABLE_STEPS[index - 1])
    if not entry or not entry.get("outputs_digest"):
        return "absent"
    return _handed_on(entry)


#: The remedies of an unpatched airport that a plain rebuild answers
#: (``O4_Tile_Failures.REMEDIES``): the warning tells the user to build
#: the tile again, so the next build must try that airport again.
_RETRY_REMEDIES = ("retry", "network", "later", "rebuild_later")


def _airports_to_retry(tile) -> list:
    """The airports the tile on disk was built WITHOUT for a cause a
    rebuild answers (issue #1352: a reused vector step never tried an
    airport whose elevation was missing again, while its warning said
    "build the tile again")."""
    import O4_Tile_Failures as FAIL
    import O4_Unpatched_Airports as UNPATCHED
    names = []
    for rec in UNPATCHED.read(tile):
        code = FAIL.code_for_stage(rec.get("stage"), rec.get("code"))
        entry = FAIL.CATALOGUE.get(code)
        if entry is not None and entry.remedy in _RETRY_REMEDIES:
            names.append(str(rec.get("icao") or "?"))
    return names


def stale_reason(tile, step: str) -> str | None:
    """None when ``step`` can be reused for ``tile``; else why not, in a
    few words for the log ("the mesh settings changed")."""
    if step not in REUSABLE_STEPS:
        return "not a reusable step"
    if os.environ.get("O4_STEP_REUSE", "1") == "0":
        return "reuse is off (O4_STEP_REUSE=0)"
    try:
        doc = _read(tile)
        entry = (doc.get("committed") or {}).get(step)
        if not entry:
            return "no record of a finished run of it"
        retry = _airports_to_retry(tile) if step == "vector" else []
        if retry:
            return "airport(s) left without a patch last time: " + \
                ", ".join(retry[:4])
        why = _changed_input(tile, step, doc, entry)
        if why:
            return why
        # The pack DSFs are the object stage's (:func:`object_stage_stale`).
        rows = _outputs(tile, step, (), entry.get("outputs") or (),
                        _excused(tile, entry))
        if _outputs_digest(rows) != _handed_outputs_digest(entry):
            return "its output files changed or are missing"
        return None
    except Exception as error:                    # never fatal: just run it
        return "its record could not be checked (%s)" % (error,)


def _changed_input(tile, step: str, doc: dict, entry: dict) -> str | None:
    """The first input of ``step`` that is not as ``entry`` recorded it, in
    a few words, or None."""
    recorded = {k: v for k, v in (entry.get("inputs") or {}).items()
                if k not in _RETIRED_KEYS}
    live = _inputs(tile, step, _previous_digest(doc, step),
                   entry.get("osm_files"), recorded)
    if live.get("band_source") == "pending":
        return "its bathymetry band has cells to fetch again"
    trusted = _trusted(entry)
    for key in sorted(set(live) | set(recorded)):
        if key in _KEYS_EQUAL_WHEN_ABSENT and key not in recorded:
            continue
        if key not in trusted and live.get(key) != recorded.get(key) \
                and not _legacy_equal(tile, key, recorded.get(key),
                                      entry.get("osm_files")):
            return _changed_words(key, live.get(key), recorded.get(key))
    return None


def predicted_reuse(tile, steps=REUSABLE_STEPS) -> tuple:
    """The planned ``steps`` a build starting now will reuse: each one
    current, and every reusable step planned before it reused too (a
    step that runs drops the records after it)."""
    reused_steps = []
    for step in REUSABLE_STEPS:
        if step not in steps:
            continue
        if stale_reason(tile, step) is not None:
            break
        reused_steps.append(step)
    return tuple(reused_steps)


def _changed_words(key, live, recorded) -> str:
    if key == "settings" and isinstance(live, dict):
        names = sorted(n for n in set(live) | set(recorded or {})
                       if live.get(n) != (recorded or {}).get(n))
        return "setting changed: " + ", ".join(names[:4])
    return {"previous": "the step before it changed its files or inputs",
            "engine": "the engine version changed",
            "code": "the engine code changed",
            "auto_patch_cfg": "the auto-patch configuration changed",
            "osm": "the OpenStreetMap data changed",
            "scenery_packs": "scenery_packs.ini changed",
            "patch_sidecars": "a patch's road levels changed",
            "patches": "an airport's apt.dat, CIFP or pack changed",
            "insets": "the airport elevation insets changed",
            "inset_cifp": "an inset airport's CIFP changed"}.get(
                key, key + " changed")


def committed_entry(tile, step: str) -> dict:
    """``step``'s committed record (``{}`` when there is none)."""
    return dict((_read(tile).get("committed") or {}).get(step) or {})


def edit_only_changes(tile) -> tuple:
    """``(patch files, None)`` when the ONLY change since the vector step
    last ran is the content of those airport patch files — every vector
    input key and every other output row is as recorded (#1323, the
    height-edit fast path's admission, spec §3A.2 / §8 item 3); else
    ``(None, why)`` in a few words."""
    if os.environ.get("O4_STEP_REUSE", "1") == "0":
        return None, "reuse is off (O4_STEP_REUSE=0)"
    try:
        doc = _read(tile)
        entry = (doc.get("committed") or {}).get("vector")
        if not entry:
            return None, "no record of a finished vector step"
        retry = _airports_to_retry(tile)
        if retry:
            return None, ("airport(s) left without a patch last time: "
                          + ", ".join(retry[:4]))
        why = _changed_input(tile, "vector", doc, entry)
        if why:
            return None, why
        known = {row[0]: row for row in entry.get("outputs") or ()}
        rows = {row[0]: row for row in _outputs(tile, "vector", (),
                                                entry.get("outputs") or ())}
        if set(rows) != set(known):
            return None, "a patch file was added or removed"
        patches = set(_patch_files(tile))
        changed = sorted(path for path, row in rows.items()
                         if (row[1], row[3]) != (known[path][1],
                                                 known[path][3]))
        if not changed:
            return None, "no patch file changed"
        others = [p for p in changed if p not in patches]
        if others:
            return None, ("a vector output other than a patch changed (%s)"
                          % os.path.basename(others[0]))
        return changed, None
    except Exception as error:                    # never fatal: just run it
        return None, "the record could not be checked (%s)" % (error,)


def record(tile, step: str, osm_files=None) -> None:
    """``step`` ran and succeeded, its outputs on disk: its record is the
    one the next build reads (#838) — written now, not at the build's end.
    ``osm_files``: the vector step's OSM inputs when it did not list them
    itself (the height-edit fast path keeps the run's own list)."""
    if step not in REUSABLE_STEPS:
        return
    try:
        doc = _read(tile)
        if step == "vector" and osm_files is None:
            osm_files = _osm_files(tile)
        inputs = _inputs(tile, step, _previous_digest(doc, step), osm_files)
        # The object stage still running beside the later steps (#1264):
        # the record names neither its packs nor its code until the join
        # cuts it again, so a build that dies first runs the stage again.
        beside = step == "mesh" and _object_stage_beside(tile)
        pack_dsfs = _journalled_dsfs(tile) if step == "mesh" and not beside \
            else []
        rows = _outputs(tile, step, pack_dsfs)
        committed = dict(doc.get("committed") or {})
        committed[step] = {"inputs": inputs, "digest": _digest(inputs),
                           "osm_files": osm_files if step == "vector"
                           else None,
                           "pack_dsfs": pack_dsfs,
                           "object_code": (_object_stage_code()
                                           if step == "mesh" and not beside
                                           else None),
                           "outputs": rows,
                           "outputs_digest": _outputs_digest(rows)}
        _write(tile, {"committed": committed})
    except Exception:
        pass


def adopt_bundle_record(tile, step: str, bundle_key: str,
                        trusted: dict) -> None:
    """A tile bundle laid ``step``'s files down (#1699): its record, as
    :func:`record` would cut it on this machine, except the
    :data:`BUNDLE_TRUSTED_KEYS` inputs, which are the bundle's recorded
    ``trusted`` values, and the outputs, which leave out
    :func:`bundle_absent_outputs`.  The record names the bundle, so
    :func:`stale_reason` reads it with the same keys and files left out.
    Only the vector step is adopted: the mesh and masks steps' inputs are
    all this machine's, and their records are cut by :func:`record` once
    their files are in place."""
    if step != "vector":
        raise ValueError("only the vector step's record is adopted from a "
                         "tile bundle, not %r" % (step,))
    unknown = sorted(set(trusted) - set(BUNDLE_TRUSTED_KEYS))
    if unknown:
        raise ValueError("a tile bundle cannot vouch for %s" % unknown)
    doc = _read(tile)
    inputs = _inputs(tile, step, _previous_digest(doc, step), [])
    inputs.update(trusted)
    entry = {"bundle": {"key": bundle_key, "trusted": sorted(trusted)}}
    rows = _outputs(tile, step, (), (), _excused(tile, entry))
    entry.update({"inputs": inputs, "digest": _digest(inputs),
                  "osm_files": [], "pack_dsfs": [], "outputs": rows,
                  "outputs_digest": _outputs_digest(rows)})
    _write(tile, {"committed": {step: entry}})


def forget_from(tile, step: str) -> None:
    """``step`` is about to run: its record no longer describes its files
    (a Stop may leave them half rewritten).  A later step's record stays
    (early cutoff, #837): it is reused only when its own files are as it
    recorded them and this build's ``step`` hands on what it was built
    from."""
    if step not in REUSABLE_STEPS:
        return
    doc = _read(tile)
    if not doc:
        return
    committed = {k: v for k, v in (doc.get("committed") or {}).items()
                 if k != step}
    _write(tile, {"committed": committed})


def reused_label(step_label: str) -> str:
    """The progress label of a reused step."""
    return "%s · reused (unchanged since the last build)" % (step_label,)
