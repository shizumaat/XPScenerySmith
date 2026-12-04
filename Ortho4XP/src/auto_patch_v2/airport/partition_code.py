"""THE PARTITION CACHE'S CODE HALF (issue #362): which modules the cached
pack reading runs through, and ONE digest of their source bytes — taken
from the sources in a checkout, and from the file the FREEZE wrote in a
frozen engine.

WHY A FILE WRITTEN AT FREEZE TIME.  A frozen engine has no source files,
and until #362 the app's VERSION stood in for the code: every app update
moved every user's partition key, whether or not one line of the reading
had changed, and OTHH paid ~500 s for it on each new version.  The specs
(``Ortho4XP.spec`` / ``Ortho4XP_Qt.spec``) now run :func:`freeze_digest`
over the same sources PyInstaller is about to compile and bundle the
answer as ``auto_patch_v2/airport/partition_code.sha256``; the frozen
engine reads that file.  Same sources, same digest — in a checkout and in
every engine frozen from it.

STDLIB ONLY, NO RELATIVE IMPORT: the specs execute this file with
``runpy`` (they never import engine packages).  Keep it that way.  The
closure, digest and digest-file mechanism is the shared one in
``src/O4_Code_Closure.py`` (#842, also stdlib only), loaded by path when
this file is executed by path; this module owns only the partition's
module lists and its file name.
"""
from __future__ import annotations

import os

__all__ = ["CODE_MODULES", "ENTRY_MODULES", "PLUMBING_MODULES",
           "DIGEST_FILENAME", "digest_of", "source_path", "freeze_digest",
           "write_freeze_digest", "frozen_digest"]

#: The file the freeze writes beside this module (one line: the digest).
DIGEST_FILENAME = "partition_code.sha256"

#: The modules the cached reading runs through — their source bytes are
#: the code half of the fingerprint.
#:
#: THE WHOLE STATIC IMPORT CLOSURE of the reading's entry modules
#: (:data:`ENTRY_MODULES`), every ``import`` in every function included,
#: sorted (issue #362).  The list was kept by hand until then and held 22
#: of these: ``basin_witness`` — where ``read_objects`` actually lives —
#: was not in it, while ``planar.basins``, which only re-exports that
#: name, was.  A stale HIT after a code change is the one failure this key
#: must not have, and "does the reading call into this module" is not a
#: question anyone can keep answering by eye; "does it import it" is one a
#: twin can (``tests/auto_patch_v2/test_partition_code_closure.py`` fails
#: on any module the closure has and this list has not, and on the
#: reverse).  The price is named: an edit to any of these re-reads the
#: pack once.  A package is listed as its ``__init__``.
CODE_MODULES: tuple[str, ...] = (
    "auto_patch_v2",
    "auto_patch_v2.airport",
    "auto_patch_v2.airport.adapted_riders",
    "auto_patch_v2.airport.airside_deck_seat",
    "auto_patch_v2.airport.airside_floor",
    "auto_patch_v2.airport.airside_group_seat",
    "auto_patch_v2.airport.anchor_rule",
    "auto_patch_v2.airport.apt_dat",
    "auto_patch_v2.airport.apt_edit",
    "auto_patch_v2.airport.apt_flatten",
    "auto_patch_v2.airport.authored_landing",
    "auto_patch_v2.airport.authored_seat",
    "auto_patch_v2.airport.backup_state",
    "auto_patch_v2.airport.basin_ring",
    "auto_patch_v2.airport.basin_witness",
    "auto_patch_v2.airport.below_grade_witness",
    "auto_patch_v2.airport.borrow",
    "auto_patch_v2.airport.bridge_approach",
    "auto_patch_v2.airport.bridge_axis",
    "auto_patch_v2.airport.bridge_family",
    "auto_patch_v2.airport.bridge_witness",
    "auto_patch_v2.airport.bridged_ground",
    "auto_patch_v2.airport.bulk_geos",
    "auto_patch_v2.airport.cluster_profile",
    "auto_patch_v2.airport.connector_track",
    "auto_patch_v2.airport.connector_warp",
    "auto_patch_v2.airport.contact",
    "auto_patch_v2.airport.cut_deck_seat",
    "auto_patch_v2.airport.cut_portal_seat",
    "auto_patch_v2.airport.cut_rise",
    "auto_patch_v2.airport.deck_carry",
    "auto_patch_v2.airport.deck_end_read",
    "auto_patch_v2.airport.deck_family_contact",
    "auto_patch_v2.airport.deck_plane_ring",
    "auto_patch_v2.airport.deck_plates",
    "auto_patch_v2.airport.deck_profile",
    "auto_patch_v2.airport.deck_riders",
    "auto_patch_v2.airport.deck_signature",
    "auto_patch_v2.airport.deck_surface",
    "auto_patch_v2.airport.deck_touch",
    "auto_patch_v2.airport.deck_track_bend",
    "auto_patch_v2.airport.dem",
    "auto_patch_v2.airport.drawn_anchor",
    "auto_patch_v2.airport.dsf",
    "auto_patch_v2.airport.entrance_seat",
    "auto_patch_v2.airport.exclusion",
    "auto_patch_v2.airport.facade",
    "auto_patch_v2.airport.file_hash",
    "auto_patch_v2.airport.file_verdict",
    "auto_patch_v2.airport.floor_rim",
    "auto_patch_v2.airport.floor_split",
    "auto_patch_v2.airport.footprint_carry",
    "auto_patch_v2.airport.footprint_connector",
    "auto_patch_v2.airport.footprint_seats",
    "auto_patch_v2.airport.footprint_unit",
    "auto_patch_v2.airport.footprint_view",
    "auto_patch_v2.airport.frame_entry",
    "auto_patch_v2.airport.free_bridge_seat",
    "auto_patch_v2.airport.free_column",
    "auto_patch_v2.airport.free_line",
    "auto_patch_v2.airport.ground_shell",
    "auto_patch_v2.airport.group_anchor",
    "auto_patch_v2.airport.hanging_objects",
    "auto_patch_v2.airport.hung_rows",
    "auto_patch_v2.airport.hung_wall_seat",
    "auto_patch_v2.airport.interior_deck",
    "auto_patch_v2.airport.isolated_seat",
    "auto_patch_v2.airport.level_base",
    "auto_patch_v2.airport.line_bend",
    "auto_patch_v2.airport.line_object",
    "auto_patch_v2.airport.line_solidity",
    "auto_patch_v2.airport.msl_feet",
    "auto_patch_v2.airport.obj8",
    "auto_patch_v2.airport.obj8_band",
    "auto_patch_v2.airport.obj8_clip",
    "auto_patch_v2.airport.obj8_drape",
    "auto_patch_v2.airport.obj8_grade",
    "auto_patch_v2.airport.obj8_memo",
    "auto_patch_v2.airport.obj8_rest",
    "auto_patch_v2.airport.obj8_roof",
    "auto_patch_v2.airport.obj8_split",
    "auto_patch_v2.airport.obj8_warp",
    "auto_patch_v2.airport.object_cut",
    "auto_patch_v2.airport.object_floor",
    "auto_patch_v2.airport.object_pack",
    "auto_patch_v2.airport.one_building",
    "auto_patch_v2.airport.one_zero",
    "auto_patch_v2.airport.open_frame_seat",
    "auto_patch_v2.airport.own_ground_coarsen",
    "auto_patch_v2.airport.pack",
    "auto_patch_v2.airport.pack_art",
    "auto_patch_v2.airport.pack_choice",
    "auto_patch_v2.airport.pack_ground",
    "auto_patch_v2.airport.pack_health",
    "auto_patch_v2.airport.pack_health.light_records",
    "auto_patch_v2.airport.pack_local",
    "auto_patch_v2.airport.pack_partition",
    "auto_patch_v2.airport.pack_patch_witness",
    "auto_patch_v2.airport.pack_terrain",
    "auto_patch_v2.airport.pack_work",
    "auto_patch_v2.airport.pad_block_seat",
    "auto_patch_v2.airport.pavement_end_plate",
    "auto_patch_v2.airport.pit_frame",
    "auto_patch_v2.airport.placement_atom",
    "auto_patch_v2.airport.placement_body",
    "auto_patch_v2.airport.placement_boxes",
    "auto_patch_v2.airport.placement_carrier",
    "auto_patch_v2.airport.placement_census",
    "auto_patch_v2.airport.placement_cockpit",
    "auto_patch_v2.airport.placement_contact",
    "auto_patch_v2.airport.placement_cut",
    "auto_patch_v2.airport.placement_deck",
    "auto_patch_v2.airport.placement_family",
    "auto_patch_v2.airport.placement_file",
    "auto_patch_v2.airport.placement_geom",
    "auto_patch_v2.airport.placement_leaves",
    "auto_patch_v2.airport.placement_motion",
    "auto_patch_v2.airport.placement_plan",
    "auto_patch_v2.airport.placement_read",
    "auto_patch_v2.airport.placement_record",
    "auto_patch_v2.airport.placement_seams",
    "auto_patch_v2.airport.placement_seat_tilt",
    "auto_patch_v2.airport.placement_targets",
    "auto_patch_v2.airport.rebake_plan",
    "auto_patch_v2.airport.relief_skin",
    "auto_patch_v2.airport.ring_contact_batch",
    "auto_patch_v2.airport.rock_witness",
    "auto_patch_v2.airport.scatter",
    "auto_patch_v2.airport.shell_ground",
    "auto_patch_v2.airport.shell_seat",
    "auto_patch_v2.airport.skirt",
    "auto_patch_v2.airport.slab_faces",
    "auto_patch_v2.airport.slab_plates",
    "auto_patch_v2.airport.soft_group",
    "auto_patch_v2.airport.soft_join",
    "auto_patch_v2.airport.split_bar",
    "auto_patch_v2.airport.split_guard",
    "auto_patch_v2.airport.stacked_contact",
    "auto_patch_v2.airport.stacked_deck",
    "auto_patch_v2.airport.stand_floor",
    "auto_patch_v2.airport.sunk_frame",
    "auto_patch_v2.airport.sunken_ramp",
    "auto_patch_v2.airport.terrain_base",
    "auto_patch_v2.airport.terrain_cut",
    "auto_patch_v2.airport.terrain_feature",
    "auto_patch_v2.airport.terrain_fill",
    "auto_patch_v2.airport.terrain_model",
    "auto_patch_v2.airport.terrain_rock",
    "auto_patch_v2.airport.terrain_shaped",
    "auto_patch_v2.airport.terrain_shell",
    "auto_patch_v2.airport.tilt_float",
    "auto_patch_v2.airport.touch_graph",
    "auto_patch_v2.airport.touch_seat",
    "auto_patch_v2.airport.underside_composite",
    "auto_patch_v2.airport.unit_underside",
    "auto_patch_v2.airport.wall_class",
    "auto_patch_v2.airport.wall_geometry",
    "auto_patch_v2.airport.wall_sheets",
    "auto_patch_v2.airport.wall_sides",
    "auto_patch_v2.airport.wall_top",
    "auto_patch_v2.airport.walled_pit",
    "auto_patch_v2.airport.walled_plate",
    "auto_patch_v2.airport.written_group",
    "auto_patch_v2.airport.zero_level_seat",
    "auto_patch_v2.geom",
    "auto_patch_v2.geom.author_ground",
    "auto_patch_v2.geom.base_slab",
    "auto_patch_v2.geom.centreline",
    "auto_patch_v2.geom.cluster_outline",
    "auto_patch_v2.geom.deg_metres",
    "auto_patch_v2.geom.diameter",
    "auto_patch_v2.geom.dsf_cell",
    "auto_patch_v2.geom.foot_planes",
    "auto_patch_v2.geom.line_walk",
    "auto_patch_v2.geom.lowest_face",
    "auto_patch_v2.geom.memo_scope",
    "auto_patch_v2.geom.pad_evidence",
    "auto_patch_v2.geom.parts",
    "auto_patch_v2.geom.place_matrix",
    "auto_patch_v2.geom.plane_groups",
    "auto_patch_v2.geom.plate_bands",
    "auto_patch_v2.geom.plate_cells",
    "auto_patch_v2.geom.point_triangle",
    "auto_patch_v2.geom.rotated_rect",
    "auto_patch_v2.geom.shape_class",
    "auto_patch_v2.geom.sunk_cluster",
    "auto_patch_v2.geom.terrain_deck",
    "auto_patch_v2.geom.triangulate",
    "auto_patch_v2.geom.underside_map",
    "auto_patch_v2.geom.union_find",
    "auto_patch_v2.geom.vector",
    "auto_patch_v2.geom.water_level",
    "auto_patch_v2.law",
    "auto_patch_v2.law.agp_schema",
    "auto_patch_v2.law.airports_schema",
    "auto_patch_v2.law.base_profile_schema",
    "auto_patch_v2.law.basin_schema",
    "auto_patch_v2.law.cockpit_schema",
    "auto_patch_v2.law.cutout_schema",
    "auto_patch_v2.law.deck_gen_schema",
    "auto_patch_v2.law.design_schema",
    "auto_patch_v2.law.eat_schema",
    "auto_patch_v2.law.flat_pack_schema",
    "auto_patch_v2.law.flat_site_schema",
    "auto_patch_v2.law.model",
    "auto_patch_v2.law.model_types",
    "auto_patch_v2.law.rebake_schema",
    "auto_patch_v2.law.reference_code",
    "auto_patch_v2.law.role_cap_schema",
    "auto_patch_v2.law.runway_ends_schema",
    "auto_patch_v2.law.tables",
    "auto_patch_v2.law.terrace_schema",
    "auto_patch_v2.law.terrain_witness_schema",
    "auto_patch_v2.law.tunnel_object_schema",
    "auto_patch_v2.law.units",
    "auto_patch_v2.law.walled_plate_schema",
    "auto_patch_v2.model",
    "auto_patch_v2.model.airport",
    "auto_patch_v2.model.deck_piece",
    "auto_patch_v2.model.floor_ground",
    "auto_patch_v2.model.frame",
    "auto_patch_v2.model.free_bridge",
    "auto_patch_v2.model.placement",
    "auto_patch_v2.model.planar",
    "auto_patch_v2.model.pulse",
    "auto_patch_v2.model.rebake",
    "auto_patch_v2.model.registries",
    "auto_patch_v2.model.speed_cuts",
    "auto_patch_v2.model.structures",
    "auto_patch_v2.model.wall_reach",
    "auto_patch_v2.model.walled_plate",
    "auto_patch_v2.planar",
    "auto_patch_v2.planar.cluster",
)

#: Where the cached reading is ENTERED: ``pack_partition.partition_pack``,
#: ``basin_witness.read_objects`` (``planar.basins.read_objects`` is this
#: same function, re-exported) and ``planar.cluster`` (``clusters``,
#: ``connector_verdicts``).
ENTRY_MODULES: tuple[str, ...] = (
    "auto_patch_v2.airport.pack_partition",
    "auto_patch_v2.airport.basin_witness",
    "auto_patch_v2.planar.cluster",
    # RULINGS 2026-11-25m: the underside maps are kept beside the partition
    "auto_patch_v2.airport.unit_underside",
)

#: The cache's own plumbing: in the closure (the reading's modules import
#: it to keep and revive records) and deliberately NOT in the digest — it
#: decides where a record is kept, never what the reading is, and a change
#: of record SHAPE is ``partition_cache.CACHE_VERSION`` / a suffix bump.
#: ``dem_witness`` (issue #382) is the same class: it passes the DEM's own
#: answers through untouched and decides only whether a record is served.
#: THE WORK POOL is the same class (issue #2176): ``pool`` /
#: ``pool_memory`` / ``pool_slots`` decide WHERE a task runs and how many
#: workers run it, never its answer (``pool.py``'s contract: the answers
#: come back in input order, and a pool that cannot answer hands the
#: caller its serial code, the same computation).  Keyed, they cost the
#: whole pack reading on every pool edit: 1.0.574 -> 1.0.575 changed ONE
#: module of this closure, ``pool_memory``'s ``ps`` call (5 lines), and
#: MMUN re-read and re-partitioned its pack (215 s).
#: THE PER-FILE READINGS' STORE is the same class (#2176): ``file_readings``
#: (with its code key and ``law.witness``, which digests the law values it
#: is keyed on) and ``part_readings`` decide whether a reading a previous
#: build kept is SERVED, never what it is — the reading's own modules are
#: keyed here, and the store keys each reading on them itself.
PLUMBING_MODULES: tuple[str, ...] = (
    "auto_patch_v2.airport.dem_witness",
    "auto_patch_v2.airport.extension_cache",
    "auto_patch_v2.airport.file_readings",
    "auto_patch_v2.airport.file_readings_code",
    "auto_patch_v2.airport.part_readings",
    "auto_patch_v2.airport.partition_cache",
    "auto_patch_v2.airport.partition_code",
    "auto_patch_v2.airport.pool",
    "auto_patch_v2.airport.pool_memory",
    "auto_patch_v2.airport.pool_slots",
    "auto_patch_v2.airport.topology_cache",
    "auto_patch_v2.law.witness",
)


#: The ONE implementation of the closure, the digest and the digest file
#: (``src/O4_Code_Closure.py``, #842).  Imported in a checkout, a test and
#: a frozen engine; loaded BY PATH when a ``.spec`` executes this file
#: with ``runpy`` (``src`` is not on ``sys.path`` then).
try:
    import O4_Code_Closure as _closure_module
    _CLOSURE = vars(_closure_module)
except ImportError:
    import runpy as _runpy
    _CLOSURE = _runpy.run_path(os.path.join(
        os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir,
        "O4_Code_Closure.py"))

#: sha256 over ``name \0 source bytes \0`` of ``(module name, source
#: path)`` pairs, ``None`` when any source is missing (the shared one).
digest_of = _CLOSURE["digest_of"]
#: ``name``'s source under ``src_root`` (the shared one).
source_path = _CLOSURE["source_path"]


def freeze_digest(src_root: str) -> str | None:
    """:func:`digest_of` over :data:`CODE_MODULES` read under ``src_root``
    (the directory holding ``auto_patch_v2``) — what the freeze writes to
    :data:`DIGEST_FILENAME`.  Equal to the checkout's own digest."""
    return _CLOSURE["modules_digest"](src_root, CODE_MODULES)


def write_freeze_digest(src_root: str, out_dir: str, *,
                        filename: str = DIGEST_FILENAME,
                        digest: str | None = None) -> str:
    """THE FREEZE'S ACT: write :func:`freeze_digest` of ``src_root`` to
    ``out_dir/<filename>`` (:data:`DIGEST_FILENAME` unless named) and
    return that path (the spec bundles it beside this module).  RAISES
    ``SystemExit`` when a listed module has no source — an engine frozen
    without the file would key the cache on its version again, silently.

    ``filename`` and ``digest`` serve the patch gate's ``provenance_code``
    (#346), which passes its own name and its own whole-tree digest,
    having refused an empty one itself."""
    if digest is None:
        digest = freeze_digest(src_root)
    return _CLOSURE["write_digest_file"](
        out_dir, filename, digest,
        "ERROR: could not digest the partition cache's code modules under "
        f"{src_root!r} (partition_code.CODE_MODULES names a module with no "
        "source file) — refusing to freeze an engine whose partition "
        "cache would key on the app version.")


def frozen_digest(directory: str | None = None, *,
                  filename: str = DIGEST_FILENAME) -> str | None:
    """The digest the freeze wrote beside this module (``directory/
    <filename>``), or ``None`` when the file is absent or is not one
    sha256 (a checkout; an engine frozen by a spec that predates it) — the
    caller then falls back."""
    d = directory if directory is not None else os.path.dirname(
        os.path.abspath(__file__))
    return _CLOSURE["read_digest"](d, filename)
