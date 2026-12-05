"""The auto-patch-v2 OBJECT STAGE after the mesh: ``rebake_after_mesh``
(the end of ``O4_Mesh_Utils.build_mesh``), the pack art checks, the
placement writes, the pack journal and the unpatched-pack restore.

Split out of ``engine_v2`` (#836): that module builds the patch (the v2
solve) in the VECTOR step; this one runs in the MESH step over the plans
and the graded surface the patch build left beside the patch.  It imports
nothing of the solve, so the mesh step's code key no longer holds it.
"""
from __future__ import annotations

import dataclasses as _dc
import os
import re
import time
import traceback
import typing as _t

# ══════════════════════════════════════════════════════════════════════════
# THE OBJECT STAGE AFTER THE MESH (RULINGS 2026-09-04i 04f-1;
# THE SEAT RETIRED 2026-09-12s, spec §8)
# ══════════════════════════════════════════════════════════════════════════
# The retired v1 Phase 2 (``post_mesh.rebake_dsf_objects``) ran at the END
# of ``O4_Mesh_Utils.build_mesh`` / ``sort_mesh``; since v1 went (RULINGS
# 2026-09-13au) that hook routes HERE, unconditionally.  What runs here is the PLACEMENT
# path and nothing else: over the tile build's own ``o4_v2_rebake_<ICAO>.
# json`` plans — BUILT HERE from the patch build's screen sidecar and the
# cached partition (owner RULINGS 2026-10-04x (1), ``object_plan.from_screen``)
# — and a sampler of the built mesh, every object is cut,
# re-anchored and placed ON the terrain (``airport/placement_*.py``).
# NO SEAT IS COMPUTED and no authored vertex is rewritten — v1's vertex
# re-bake (``_decision_from_seats`` -> ``object_rebake.apply``, the
# ``o4_v2_rebake_result_*`` sidecars) is a refuted mechanism, DELETED.
# The pack's ``.obj.anchor_bak`` survives as the RESTORE (spec §10): a
# pack authored under the seat is put back before the placement writes.
# ``modify_custom_airports`` is honoured exactly as v1 honours it: OFF =
# measure-only, nothing is written.

#: RULINGS 2026-09-09w (3): the pipeline's own plan file names —
#: ``o4_v2_rebake_<ICAO>.json`` (``model.rebake.PLAN_FILENAME``) and
#: nothing else in the patch directory.  A tool's
#: ``o4_v2_rebake_<ICAO>.seat.json`` is NOT a plan.
#: ``~<k>``: an objects-only COMPANION pack's plan (``airport/companion``)
_PLAN_NAME_RE = re.compile(r"^o4_v2_rebake_(?!result_)[A-Za-z0-9]{2,8}(~\d+)?\.json$")

#: Verbosity of the one line the ``modify_custom_airports`` stand-down
#: prints (issue #42).  ABOVE the default (``O4_UI_Utils.verbosity`` 1), so
#: the owner's console stays clean when the box is unchecked while ``-v2``
#: still records which switch stood the stage down.
_STAND_DOWN_VERBOSITY = 2


# ── THE PLACEMENT PATH (owner RULINGS 2026-09-11b / 11e (3)) ─────────────
# THE ONLY OBJECT STAGE (owner RULINGS 2026-09-12s, spec §8: the seat is
# RETIRED — deleted, not gated, and with it the ``[rebake] placement``
# key that used to choose between them).  X-Plane places every object on
# the terrain under its own anchor: NO SEAT IS COMPUTED and no authored
# vertex is rewritten — the plan is built (conversions for every MSL/AGL
# row, splits with coarsened bodies and placed anchors), the cut files
# are written into the pack's ``objects/`` under new names, the DSF is
# edited, encoded, verified and backed up, the READ path's text-dump
# cache is refreshed and the placement plan lands beside the patch.

def mesh_placement_sampler(mesh_path: str,
                           bounds: tuple[float, float, float, float],
                           sampler=None):
    """The BUILT MESH as the placement stage reads it: ``sample(lat, lon)
    -> (z, is_water) | None`` with ``.many`` over the same grid index
    (RULINGS 2026-09-12g), ``None`` outside every retained triangle and
    for a non-finite height.  ONE adapter for the app
    (:func:`rebake_after_mesh`) and the replay instrument
    (``tools/obj8_split_report.py --mesh``, lane seat610): the dry run on
    the graded surface cannot see a body seated against mesh ground that
    slopes under one building (#625), so the instrument reads the same
    mesh the app seated on, through the same adapter.  ``sampler``: a
    ``MeshElevationSampler`` already built over ``bounds`` (a tile DSF's
    drawn triangles, ``guest_stage``) in place of reading ``mesh_path``."""
    import math

    from .mesh_sampler import MeshElevationSampler, OutsideMeshError
    if sampler is None and mesh_path.lower().endswith(".dsf"):
        # #2129: a tile whose .mesh is gone reads the DSF its build wrote
        # (``guest_stage.own_ground``), as X-Plane draws it
        from .guest_stage import _dsf_sampler
        sampler = _dsf_sampler(mesh_path, bounds)
    if sampler is None:
        sampler = MeshElevationSampler(mesh_path, bounds)

    def _sample(lat: float, lon: float, _s=sampler):
        try:
            s = _s.sample_at(lat, lon)
        except OutsideMeshError:
            return None
        z = float(s.elevation_metres)
        return (z, bool(s.is_water)) if math.isfinite(z) else None

    def _sample_many(lats, lons, _s=sampler):
        """The same grid index, one call for a whole batch.  Point-for-
        point identical to ``_sample`` — the non-finite guard included."""
        out = []
        for s in _s.sample_many(lats, lons):
            if s is None:
                out.append(None)
                continue
            z = float(s.elevation_metres)
            out.append((z, bool(s.is_water)) if math.isfinite(z) else None)
        return out

    _sample.many = _sample_many
    # #2042: what a second reading of the same mesh needs (the graded
    # facades may reach past the plan's own box)
    _sample.mesh_path, _sample.bounds = mesh_path, tuple(bounds)
    return _sample


def _facade_surface(mesh_sample, dump, pack_root: str, surface):
    """#2042: the built mesh over the pack's graded facades — ``surface``
    when its box already holds them, else a reading of the same mesh
    widened to them (a 6 km shoreline facade outruns the objects' box)."""
    from auto_patch_v2.airport import facade_seat as _fs
    return _widened(mesh_sample, _fs.candidates_box(_fs.candidates(dump, pack_root)),
                    surface)


def _agp_published(graded_doc):
    """#2090 A6: the graded surface's published AGP groups (``None`` when
    it predates the key)."""
    from auto_patch_v2.airport.placement_read import agp_groups_from_graded_doc
    return agp_groups_from_graded_doc(graded_doc)


def _agp_surface(mesh_sample, dump, pack_root: str, surface):
    """#2090: the built mesh over the pack's on-ground ``.agp`` ground
    points, carrying ``surface``'s graded roles (the group governor)."""
    from auto_patch_v2.airport import agp_ground as _ag
    return _widened(mesh_sample, _ag.ground_box(_ag.candidates(dump, pack_root)),
                    surface)


def _shell_surface(mesh_sample, plan_, surface):
    """#2272 round 3: the built mesh over the plan's kept terrain shells
    (``shell_seat.shells_box``: a shell is seated by its skirt on it)."""
    from auto_patch_v2.airport import shell_seat as _ss
    return _widened(mesh_sample, _ss.shells_box(getattr(plan_, "authored_seats", ()) or ()),
                    surface)


def _widened(mesh_sample, box, surface):
    """``surface`` when its box already holds ``box``, else a reading of
    the same mesh widened to it (the roles ``surface`` carries kept)."""
    have = getattr(mesh_sample, "bounds", None)
    path = getattr(mesh_sample, "mesh_path", None)
    if box is None or have is None or path is None or (
            have[0] <= box[0] and have[1] <= box[1]
            and have[2] >= box[2] and have[3] >= box[3]):
        return surface
    wide = (min(have[0], box[0]), min(have[1], box[1]),
            max(have[2], box[2]), max(have[3], box[3]))
    out = _placement_surface(mesh_placement_sampler(path, wide))
    for k in ("roles", "rolled_on"):
        if hasattr(surface, k):
            setattr(out, k, getattr(surface, k))
    return out


def _sink_surface(mesh_sample, dump, pack_root: str, bar_m: float, surface):
    """#2293: the built mesh over the dump's sunk rows (``buried_sink.
    sinks_box``: a stock row stands in no plan's bounds)."""
    from auto_patch_v2.airport import buried_sink as _bs
    return _widened(mesh_sample, _bs.sinks_box(dump, bar_m, pack_root), surface)


def _sampler_bounds(plan_, patch_dir: str) -> tuple[float, float, float, float]:
    """The mesh the placement stage samples: the plan's witnesses and the
    runway ends of the graded surface beside the patch (RULINGS 2026-11-10i,
    #1977: an approach-light set is seated at the end's solved elevation,
    which may lie outside every plan member's box)."""
    from auto_patch_v2.airport.centreline_seat import bounds_with_ends
    from auto_patch_v2.model.rebake import graded_surface_path
    ends = ()
    try:
        import json as _json
        with open(graded_surface_path(patch_dir, plan_.icao), encoding="utf-8") as fh:
            ends = (_json.load(fh).get("provenance") or {}).get("runway_ends") or ()
    except (OSError, ValueError):
        pass
    return bounds_with_ends(plan_.bounds(), ends)


def _placement_surface(mesh_sample):
    """The placement stage's design surface over a mesh sampler
    (RULINGS 2026-09-12g (2)).

    Two things the bare closure this replaced did not do, both measured
    on the shipped 1.0.320 LEMD frame:

    * ``.many`` — ``placement_geom.surface_many`` batches only when the
      sampler carries it, so 103,479 of the stage's 302,532 queries were
      taking the per-point fallback and the vectorised reading §16b was
      designed on was never taken by the app.  Here it is, backed by
      ``MeshElevationSampler.sample_many`` through ``mesh_sample.many``
      (and by a plain loop when the sampler offers none, so a graded or
      synthetic sampler still satisfies the protocol).
    * a ``(lat, lon)`` MEMO — 165,114 of those 302,532 queries were
      unique; 45 % were exact repeats.  The memo is keyed on the float
      pair as given, so a repeat is a repeat only when it is bit-equal,
      and no answer can differ from the sampler's own.
    """
    memo: dict[tuple[float, float], float | None] = {}
    #: §16e / R12 amendment 1: THE WATER BIT, beside the height.  The mesh
    #: is a datum at 0.00 over water and half of OTHH's Bridge_01 stands
    #: over the canal, so a datum's stations must be able to discard a
    #: sample on water — the SAME discard the retired seat's
    #: ``_plate_reading`` / ``_abutment_grade`` made.  It rides the
    #: surface callable as ``.water``, the way ``.roles`` and ``.many``
    #: do, so no caller between here and ``anchor_rule`` grows an
    #: argument; it is asked only at a datum's stations (OTHH: 1,033
    #: points of the stage's 336,003).
    wmemo: dict[tuple[float, float], bool] = {}
    batch = getattr(mesh_sample, "many", None)

    def _surface(lat: float, lon: float):
        key = (lat, lon)
        if key in memo:
            return memo[key]
        s = mesh_sample(lat, lon)
        z = None if s is None else float(s[0])
        memo[key] = z
        return z

    def _surface_many(lats, lons):
        lats = list(lats)
        lons = list(lons)
        answers: list[float | None] = [None] * len(lats)
        wanted: list[int] = []
        want_lat: list[float] = []
        want_lon: list[float] = []
        for index, (lat, lon) in enumerate(zip(lats, lons)):
            key = (lat, lon)
            if key in memo:
                answers[index] = memo[key]
            else:
                wanted.append(index)
                want_lat.append(lat)
                want_lon.append(lon)
        if wanted:
            if batch is not None:
                sampled = batch(want_lat, want_lon)
            else:
                sampled = [mesh_sample(a, o)
                           for a, o in zip(want_lat, want_lon)]
            for index, lat, lon, s in zip(wanted, want_lat, want_lon,
                                          sampled):
                z = None if s is None else float(s[0])
                memo[(lat, lon)] = z
                answers[index] = z
        return answers

    def _water(lat: float, lon: float) -> bool:
        key = (lat, lon)
        hit = wmemo.get(key)
        if hit is None:
            s = mesh_sample(lat, lon)
            hit = bool(s[1]) if (s is not None and len(s) > 1) else False
            wmemo[key] = hit
        return hit

    _surface.many = _surface_many
    _surface.water = _water
    return _surface


# ── MISSING ART (owner RULINGS 2026-10-06c, issue #433) ──────────────────
# X-Plane drops a WHOLE pack when its DSF declares one definition it
# cannot find.  Before the object stage reads or rewrites a pack's DSF the
# declared definitions are resolved (``auto_patch_v2.airport.pack_art``);
# a pack that fails is NAMED — one log line, one ``PackMissingArt`` event —
# and the DSF is written without the missing definitions ONLY when the
# user accepted that: the build request's ``missing_art="omit"``, or the
# pack's record already holding the acceptance of THIS pristine DSF and
# THIS missing set.  Nothing is omitted silently, and a harness / lane
# build (measure-only) only reports.

#: the build request's ``missing_art`` keyword for an in-process build
#: (``"omit"`` | ``"leave"`` | ``None`` = warn and leave the pack as it is;
#: a worker child carries it on its tile configuration instead)
MISSING_ART_POLICY: str | None = None


def set_missing_art_policy(policy: str | None) -> None:
    """The session's setter (``o4_engine.session.build``)."""
    global MISSING_ART_POLICY
    MISSING_ART_POLICY = policy if policy in ("omit", "leave") else None


class _PackArt(_t.NamedTuple):
    """One pack's missing-art verdict for one tile's DSF."""

    pack_name: str
    dsf_path: str
    missing: tuple        # ``pack_art.MissingDef`` rows; () = all installed
    omit: bool            # the user accepted building without them
    stale: bool           # the live DSF carries an omission that no longer holds
    current: bool = False  # the live DSF already carries THIS omission


class _PackDump(_t.NamedTuple):
    """One writable pack's tile DSF and the dump of its PRISTINE file —
    what the pack checks (missing art, old forests) read."""

    pack_name: str
    dsf_path: str
    pristine: str
    dump_path: str
    xroot: str


def pack_dump(pack_root: str, lat: int, lon: int, *,
              read_only: bool) -> _PackDump | None:
    """The pack's tile DSF and its pristine dump, or ``None`` when there
    is nothing to judge (no DSF, no dump, a pack X-Plane does not load or
    this engine does not write).  ``read_only`` never runs DSFTool: the
    cached dump or nothing."""
    import O4_File_Names as FNAMES
    import O4_Scenery_Packs as _SP
    from auto_patch_v2.airport import dsf as _dsf2
    from auto_patch_v2.airport.dsf_write import pristine_dsf_path

    from . import dsf_reader as _DSFR
    from .post_mesh import _is_protected_scenery_root

    if (not pack_root or not os.path.isdir(pack_root)
            or _is_protected_scenery_root(pack_root)
            or not _SP.pack_enabled(pack_root)):
        return None
    dsf_path = _dsf2.dsf_path_in_pack(pack_root, lat, lon)
    if not os.path.isfile(dsf_path):
        return None
    pack_name = os.path.basename(os.path.normpath(pack_root))
    mod_root = FNAMES.airport_mod_cache_root()
    pristine = pristine_dsf_path(dsf_path)
    dump_path = (_dsf2.find_text_dump(mod_root, pack_name, lat, lon, pristine)
                 if read_only else _DSFR.ensure_dsf_text_path(
                     pristine, _dsf2.mod_cache_dir(mod_root, pack_name)))
    if not dump_path:
        return None
    xroot = os.path.dirname(os.path.dirname(os.path.abspath(pack_root)))
    return _PackDump(pack_name, dsf_path, pristine, dump_path, xroot)


def _pack_art(pack_root: str, lat: int, lon: int, *, read_only: bool,
              policy: str | None) -> "_PackArt | None":
    """THE CHECK for one pack's tile DSF, or ``None`` when there is nothing
    to judge (:func:`pack_dump`, or no library index)."""
    from auto_patch_v2.airport import backup_state as _bs
    from auto_patch_v2.airport import pack_art as _pa
    from auto_patch_v2.airport.file_hash import sha256_file

    from . import agp_reader as _agp

    pd = pack_dump(pack_root, lat, lon, read_only=read_only)
    if pd is None:
        return None
    pack_name, dsf_path, pristine, dump_path, xroot = pd
    # the merged index, rebuilt when stale (a cache-version bump, #950),
    # not the read-only sidecar: the art check must not judge by an old one
    index = _agp.get_library_index(xroot)
    missing = _pa.missing_definitions(
        pack_root, dump_path, index, lambda: _agp.other_export_names(xroot))
    if missing is None:
        return None
    entry = _bs.dsf_entry(_bs.read_record(dsf_path), os.path.basename(dsf_path))
    recorded = isinstance(entry.get("omitted_art"), dict)
    current = bool(recorded and missing
                   and _pa.accepted(entry, sha256_file(pristine), missing))
    omit = False
    if missing and _pa.can_omit(missing) and policy != "leave":
        omit = policy == "omit" or current
    stale = recorded and not (omit and current)
    return _PackArt(pack_name, dsf_path, tuple(missing), omit, stale,
                    current)


def _announce_pack_art(art: "_PackArt", pack_root: str, lat: int, lon: int,
                       state: str, error: str = "") -> None:
    """The one log line and the one ``PackMissingArt`` event of a pack
    that fails the check."""
    import O4_UI_Utils as UI
    from auto_patch_v2.airport import pack_art as _pa
    UI.vprint(0, "  " + _pa.log_line(art.pack_name, art.missing)
              + {"omitted": " — written WITHOUT them, as you accepted "
                            "(the original DSF is kept as its backup)",
                 "failed": f" — the DSF without them could not be written "
                           f"({error})"}.get(state, ""))
    UI.pack_missing_art(pack=art.pack_name, pack_root=pack_root, lat=lat,
                        lon=lon, state=state, error=error,
                        **_pa.summary(art.missing))


def _write_art_only(art: "_PackArt", pack_root: str, icao: str = "") -> None:
    """Write the pack DSF with NO edit of this airport's but the art
    decision: without ``art.missing`` when the user accepted, with
    everything back when an earlier omission no longer holds.  Every
    airport's recorded placement edits are re-applied (#25's composition);
    the dump cache is refreshed as the object stage refreshes it."""
    import O4_File_Names as FNAMES
    from auto_patch_v2.airport import dsf as _dsf2
    from auto_patch_v2.airport import dsf_write as _dw
    from auto_patch_v2.model.placement import BACKUP_SUFFIX, PlacementPlan, Provenance

    from . import dsf_reader as _DSFR
    plan = PlacementPlan("", art.pack_name, pack_root, art.dsf_path,
                         art.dsf_path + BACKUP_SUFFIX,
                         Provenance("", _engine_version(), "", {}))
    # #598: a no-op outside a build's object stage (the user's command)
    from auto_patch_v2.airport import pack_journal as _pj
    from auto_patch_v2.airport import pack_lock as _lock

    from . import pack_copy as _copy
    with _lock.hold(pack_root, allow_live_install=_copy.write_guard(pack_root)):     # #1884 B3
        _pj.snapshot(pack_root, art.dsf_path)
        _dw.write_pack(pack_root, plan, _DSFR._dsftool_path() or "DSFTool",
                       allow_live_install=_copy.write_guard(pack_root),
                       engine_version=_engine_version(),
                       omit=art.missing if art.omit else ())
    _DSFR.ensure_dsf_text_path(art.dsf_path, _dsf2.mod_cache_dir(
        FNAMES.airport_mod_cache_root(), art.pack_name))


def omit_missing_art(pack_root: str, lat: int, lon: int) -> dict:
    """THE OFFER, ACCEPTED outside a build (the ``omit_missing_art``
    command): re-check the pack and write its DSF without what is still
    missing.  Returns the ``PackMissingArt`` fields, ``state`` saying what
    happened (``"omitted"`` | ``"failed"`` | ``"none"`` — nothing missing
    any more).  Never raises."""
    import O4_UI_Utils as UI
    from auto_patch_v2.airport import pack_art as _pa
    out = {"pack": os.path.basename(os.path.normpath(pack_root or "")),
           "pack_root": pack_root, "lat": int(lat), "lon": int(lon),
           "state": "none", "error": ""}
    art = None
    try:
        art = _pack_art(pack_root, int(lat), int(lon), read_only=False,
                        policy="omit")
        if art is None or not art.missing:
            return out
        out.update(_pa.summary(art.missing))
        if not art.omit:
            raise RuntimeError("a terrain definition cannot be omitted")
        _write_art_only(art, pack_root)
        out["state"] = "omitted"
    except Exception as exc:
        out["state"], out["error"] = "failed", str(exc)
        UI.vprint(2, traceback.format_exc())
    if art is not None and art.missing:
        _announce_pack_art(art, pack_root, int(lat), int(lon), out["state"],
                           out["error"])
    return out


def _art_stage(plan_, tile, *, writes: bool, place: bool) -> "_PackArt | None":
    """The missing-art step of ONE airport's pack, ahead of its object
    stage.  Returns the verdict for the placement write to carry, or
    ``None`` when there is nothing to say or do.

    When no placement write follows (``place`` False, or a read-only
    run) the step is finished here: the art decision is written when it
    changes the DSF, and the pack is named.  Otherwise
    :func:`_art_after_place` finishes it with what the write did — the
    event never claims an omission before it is on disk."""
    policy = getattr(tile, "missing_art", None) or MISSING_ART_POLICY
    try:
        art = _pack_art(getattr(plan_, "pack_root", "") or "", tile.lat,
                        tile.lon, read_only=not writes, policy=policy)
    except Exception as exc:
        # the check never costs an airport its object stage
        import O4_UI_Utils as UI
        UI.vprint(1, f"  [pack] missing-art check skipped ({exc})")
        UI.vprint(2, traceback.format_exc())
        return None
    if art is None or not (art.missing or art.stale):
        return None
    if not writes:
        if art.missing:                 # a harness / measure-only run REPORTS
            _announce_pack_art(art, plan_.pack_root, tile.lat, tile.lon,
                               "found")
        return art
    if not place:
        _art_after_place(art, plan_, tile, written=False)
    return art


def _art_after_place(art: "_PackArt", plan_, tile, *, written: bool) -> None:
    """Finish the missing-art step once the placement write is done (or
    did not happen: ``written`` False).  A write that did not carry the
    decision is made here alone — unless the live DSF already carries
    exactly this omission — then the pack is named with what is on
    disk: ``"omitted"`` | ``"failed"`` | ``"found"`` (left as it is)."""
    state, error = "found", ""
    if written:
        state = "omitted" if art.omit else "found"
    elif (art.omit and not art.current) or art.stale:
        try:
            _write_art_only(art, plan_.pack_root)
            state = "omitted" if art.omit else "found"
        except Exception as exc:
            if art.omit:
                state, error = "failed", str(exc)
            import O4_UI_Utils as UI
            UI.vprint(2, traceback.format_exc())
    elif art.omit:
        state = "omitted"               # already on disk, as accepted
    if art.missing:
        _announce_pack_art(art, plan_.pack_root, tile.lat, tile.lon, state,
                           error)


def _place_objects(plan_, law, mesh_sample, tile, patch_dir: str,
                   write_enabled: bool, measure_only: bool,
                   omit: _t.Sequence = (), plan_key: str = "",
                   foreign: _t.Sequence = ()) -> dict:
    """One airport's placement write (RULINGS 2026-09-11e (3)).  Returns
    the counts; raises nothing the caller does not already catch.
    ``omit`` is the missing art the user accepted to build without
    (:func:`_art_stage`); the DSF write drops it.  ``foreign``: the part
    outlines of the airport's SIBLING plans (main + companions), which
    block an isolated share (§9a, ``isolated_seat``).

    Two halves (#412 2b): :func:`_plan_half` READS (the pack's dump, the
    mesh, the design surface) and plans; :func:`_write_half` writes.  A
    tile's later airports may have their plan half computed ahead, in
    worker processes (``object_stage_ahead``), and only the write half
    runs here in the tile's order."""
    half = _plan_half(plan_, law, mesh_sample, tile, patch_dir, write_enabled,
                      measure_only, plan_key=plan_key, foreign=foreign)
    if half is None:
        return {}
    return _write_half(half, law, tile, patch_dir, write_enabled, measure_only,
                       omit=omit, plan_key=plan_key)


@_dc.dataclass
class _PlanHalf:
    """What :func:`_plan_half` hands :func:`_write_half` — picklable, so a
    worker process can compute it (``ground``: the neighbour ground,
    ``tile_route.neighbour_ground``, whose ``.mark`` the write reads — or,
    from a worker, the ``{tile: mark}`` it read)."""
    plan_: _t.Any
    plan: _t.Any
    files: _t.Any
    counts: dict
    siblings: list
    chains: list
    graded: _t.Any
    target_root: str
    cache: str
    digest: str
    pack_name: str
    ground: _t.Any
    #: the sampler's ``(w, s, e, n)``: what a guest mark not read ahead is
    #: read over (:func:`_guest_mark`)
    bounds: _t.Any = None


def _guest_mark(half: _PlanHalf, tile):
    """The write's ``guest_ground``: ``half.ground.mark``, or — for a half
    computed in a worker — the marks it read, and for a tile it did not
    read, the same neighbour ground the serial path reads, built lazily."""
    if not isinstance(half.ground, dict):
        return half.ground.mark
    import O4_File_Names as FNAMES
    from auto_patch_v2.airport import tile_route as _route

    from . import guest_stage as _guests
    known = dict(half.ground)
    fresh: list = []

    def mark(t) -> str:
        k = (int(t[0]), int(t[1]))
        if k not in known:
            if not fresh:
                fresh.append(_route.neighbour_ground(
                    half.plan_.icao, (tile.lat, tile.lon), FNAMES.Elevation_dir,
                    float(getattr(tile, "airport_elevation_inset_feather_m", 60.0)
                          or 60.0),
                    meshes=_guests.neighbour_meshes(tile, half.bounds)))
            known[k] = fresh[0].mark(k)
        return known[k]
    return mark


def _plan_half(plan_, law, mesh_sample, tile, patch_dir: str,
               write_enabled: bool, measure_only: bool, *, plan_key: str = "",
               foreign: _t.Sequence = ()) -> "_PlanHalf | None":
    """:func:`_place_objects`' reading half: ``None`` where the pack has
    no DSF or no dump (nothing is placed)."""
    import O4_File_Names as FNAMES
    import O4_UI_Utils as UI
    from auto_patch_v2.airport import deck_profile as _dprof
    from auto_patch_v2.airport import dsf as _dsf2
    from auto_patch_v2.airport import floor_deck_ends as _fde
    from auto_patch_v2.airport import free_column as _fcol
    from auto_patch_v2.airport import ground_frame_riders as _gfr
    from auto_patch_v2.airport import placement_write as _pw
    from auto_patch_v2.airport import split_bar as _sbar
    from auto_patch_v2.airport import touch_seat as _tseat

    from . import dsf_reader as _DSFR
    from . import pack_copy as _copy
    pack_name = os.path.basename(os.path.normpath(plan_.pack_root))
    # ``--pack-copy``: the write targets the clone, never the install
    target_root = _copy.ensure_copy(plan_.pack_root) or plan_.pack_root
    dsf_path = _dsf2.dsf_path_in_pack(target_root, tile.lat, tile.lon)
    if not os.path.isfile(dsf_path):
        UI.vprint(1, f"  [v2 placement] {plan_.icao}: no DSF at {dsf_path}; skipped")
        return None
    cache = _dsf2.mod_cache_dir(FNAMES.airport_mod_cache_root(), pack_name)
    # the PRISTINE dump (§3.4, RULINGS 2026-09-11m): ONE resolver, and
    # the cache entry is keyed on that file's CONTENT
    from auto_patch_v2.airport.dsf_write import pristine_dsf_path
    dump_path = _DSFR.ensure_dsf_text_path(pristine_dsf_path(dsf_path), cache)
    if not dump_path:
        UI.vprint(1, f"  [v2 placement] {plan_.icao}: no DSF text dump; skipped")
        return None
    dump = _dsf2.read_dump(dump_path)

    # #1884 / #2129: past this tile's edge the split reads the ground the
    # neighbour tile draws (its built mesh, else the airport's own DEM) —
    # the bodies there are written in that tile's DSF (``tile_route``)
    from auto_patch_v2.airport import tile_route as _route

    from . import guest_stage as _guests
    _here = (tile.lat, tile.lon)
    _ground = _route.neighbour_ground(
        plan_.icao, _here, FNAMES.Elevation_dir,
        float(getattr(tile, "airport_elevation_inset_feather_m", 60.0) or 60.0),
        meshes=_guests.neighbour_meshes(tile, getattr(mesh_sample, "bounds", None)))
    _surface = _placement_surface(_route.with_neighbour_ground(
        mesh_sample, _here, _ground))

    # §6's CLASS RULE reads the emitted surface (lane v2planfix): without
    # the pads and rims ``classify_body`` can never answer ``building`` or
    # ``basin``, and the shipped path passed NEITHER — every shipped body
    # fell through to ``other`` while ``tools/obj8_split_report.py``,
    # deriving them from the same file, classified both.  ONE derivation,
    # ``placement_plan.pads_rims_from_graded``, two callers.
    from auto_patch_v2.airport import placement_boxes as _pb
    from auto_patch_v2.airport import placement_plan as _pp
    pads, rims = (), ()
    decks: tuple = ()                                               # §49
    jetway_strips: tuple = ()          # jetway-strip spec §4 (C17), #31
    drape, drape_law = {}, None        # owner RULINGS 2026-10-14d (1)
    _gd = None
    from auto_patch_v2.model.rebake import graded_surface_path
    graded = graded_surface_path(patch_dir, plan_.icao)
    if os.path.isfile(graded):
        try:
            import json as _json
            with open(graded, encoding="utf-8") as _fh:
                _gd = _json.loads(_fh.read())
            pads, rims = _pp.pads_rims_from_graded_doc(_gd)
            decks = _pp.decks_from_graded_doc(_gd)                  # §49
            from auto_patch_v2.airport.cut_rise import rises_from_graded_doc
            _surface.rises = rises_from_graded_doc(_gd)             # #2356
            jetway_strips = tuple((_gd.get("provenance") or {})
                                  .get("jetway_strips") or ())
            # §17 (owner RULINGS 2026-09-12am (2)): the FACE ROLE under a
            # point, off the SAME parsed document — what says whether a
            # foot stands where the aircraft ROLLS.  §9's anchor reads it
            # through the sampler (``surface.roles`` beside
            # ``surface.many``): a body every foot of which stands on
            # rolled-on pavement keeps the MEDIAN of its feet instead of
            # its low-side one.  Without this the shipped path would take
            # the low-side rule everywhere while the dry-run tool took the
            # median — the v2planfix defect over again.
            from auto_patch_v2.law import tables as _T
            _surface.roles = _pb.graded_roles_from_doc(
                _gd, rank=lambda r: _T.authority_rank(law, r))
            _surface.rolled_on = frozenset(_T.rolled_on_roles(law))
            UI.vprint(1, f"  [v2 placement] {plan_.icao}: design surface "
                         f"{len(pads)} object pad(s), {len(rims)} structure "
                         f"rim(s), {len(_surface.roles.faces)} graded face(s) "
                         f"for the §17 motion rule")
        except Exception as exc:                   # a malformed surface
            UI.vprint(1, f"  [v2 placement] {plan_.icao}: {os.path.basename(graded)} "
                         f"unreadable ({exc}) — pads/rims unavailable")
    else:
        UI.vprint(1, f"  [v2 placement] {plan_.icao}: no {os.path.basename(graded)} "
                     "beside the patch — no body can classify as building or basin")
    # #1645: one airport's plan names the rows of every tile it touches;
    # this tile's DSF is written from its own rows and riders, BEFORE any
    # reader keys on a member id (``tile_rows.for_tile``)
    from auto_patch_v2.airport.tile_rows import for_tile as _for_tile
    plan_, jetway_strips = _for_tile(plan_, jetway_strips, (tile.lat, tile.lon))
    # owner RULINGS 2026-10-14d (1): the base slabs over sloping ground DRAPE
    # (their up faces laid on this surface); a failure here drapes nothing
    # and never costs the pads above
    if _gd is not None:
        try:
            from auto_patch_v2.airport import slab_drape as _sd
            drape, drape_law, _drows = _sd.drape_for_graded(plan_, _gd, law, _surface)
            for _r in _drows:
                UI.vprint(1, f"  [v2 placement] {plan_.icao}: base slab "
                             f"{_r.resource} c{_r.comp} {_r.open_m2:,.0f} m2 at "
                             f"{_r.lat:.6f}, {_r.lon:.6f}: ground relief "
                             f"{_r.relief_m:.2f} m -> "
                             + ("DRAPED" if _r.drape else "rigid")
                             + ("" if _r.touches else " (no wall: drape side)"))
        except Exception as exc:
            drape, drape_law = {}, None
            UI.vprint(1, f"  [v2 placement] {plan_.icao}: base-slab drape read "
                         f"failed ({exc}) — no slab drapes")

    from auto_patch_v2.airport.line_object import ribbon_law as _ribbon_law
    from auto_patch_v2.law.tables import law_tables_digest
    digest = str(law_tables_digest().get("sha256") or "")
    # issue #1213: the plan below ran 25+ min at KMCI with no line at all —
    # the ONE time-gated heartbeat reads the stages' pulse (``units 12/41``)
    from auto_patch_v2.model import pulse as _pulse

    from . import progress as _progress
    _pulse.clear()
    _hb = _progress.Heartbeat(
        lambda t, _i=plan_.icao: UI.vprint(1, f"  [v2 placement] {_i}: {t}"),
        lambda: (1, "placement plan"), _pulse.describe)
    with _hb:
        plan, files, ss = _pw.build_plan(
            plan_, dump, _surface, icao=plan_.icao, pack_name=pack_name,
            pack_root=target_root, dsf_path=dsf_path,
            split_tol_m=law.tables.structures.placement.split_tol_m,
            elevated_base_m=law.tables.structures.rebake.elevated_base_m,
            line_segment_m=law.tables.structures.placement.line_segment_m,
            line_stations_max=law.tables.structures.rebake.line_object_stations_max,
            line_ratio=law.tables.structures.rebake.line_object_ratio,
            line_max_h=law.tables.structures.rebake.line_object_max_h,
            line_ribbon=_ribbon_law(law),
            foot_band_m=law.tables.structures.basin.contact_band_m,
            coarsen_reach_m=law.tables.structures.placement.coarsen_reach_m,
            contact_eps_m=law.tables.structures.placement.contact_eps_m,
            rigid_reach_m=law.tables.structures.placement.rigid_reach_m,
            # (A), owner RULINGS 2026-09-12ap: the height a cross-member
            # §16c (7) bind may move a body off its OWN ground.
            bind_ground_m=law.tables.emit.cockpit.visual_m,
            # #610/#625: a body under ONE roof with the cluster is bound past
            # that test while the step at its feet is under the terrace floor
            # (a weld, RULINGS 2026-09-30i); a terrace-sized step is the
            # terrain's to adapt and is reported, not seated
            roof_bind_m=law.tables.emit.terrace.pad_terrace_floor_m,
            # §16f (7) (owner RULINGS 2026-09-13bj item 1): the footprint-union
            # area above which a family is a CLUSTER and seats as one unit.
            cluster_min_m2=law.tables.structures.placement.cluster_pad_min_m2,
            # §16g (owner RULINGS 2026-09-13bo): the FOOTPRINT UNIT and the
            # only cut (the HECA elevated-rail connector class).
            touch_m=law.tables.structures.placement.footprint_touch_m,
            connector_span_m=law.tables.structures.placement.connector_span_m,
            # §16g (10) (4) (owner RULINGS 2026-09-14ah): only a WALLED body
            # links a unit — a floor slab, a plate, a deck or a canopy is a
            # LEAF, seated on its own ground and never a link.
            chain_min_height_m=law.tables.structures.placement.chain_min_height_m,
            # RULINGS 2026-10-14p (3) (#709): a building's small pieces ride its walls
            piece_reach_m=law.tables.structures.placement.piece_reach_m,
            # S6 CONTENTS (issue #30 / #10): a leaf inside a walled host is the
            # host's CONTENTS and rides the host's unit (never decomposed apart)
            contents_min_fraction=(law.tables.structures.placement
                                   .contents_min_fraction),
            # §16g (10) (4) AMENDED (owner RULINGS 2026-09-27a (1), #69): a
            # roof/floor SHEET overlapping two walled bodies links them
            sheet_chain_min_fraction=(law.tables.structures.placement
                                      .sheet_chain_min_fraction),
            # §16g (10) (9) (2) (owner RULINGS 2026-09-14az): the unit seated
            # on a pad takes the pad's LOW side, not its median
            low_side=bool(getattr(law.tables.structures.placement,
                                  'pad_between_aprons', False)),
            # §16g (5) (owner RULINGS 2026-09-13cb): "on ground" is only where
            # the terrain at the anchor already IS the unit's datum
            hard_tol_m=law.tables.emit.design.hard_tol_m,
            # §16e (6): the deck end line's LANDWARD WALK to the graded face
            # the deck connects to (RULINGS 2026-09-13v).
            abutment_step_m=law.tables.structures.bridge.abutment_sample_step_m,
            abutment_walk_max_m=law.tables.structures.bridge.abutment_walk_max_m,
            pads=pads, rims=rims,
            # §49: the emitted deck faces are a datum for the bodies on them
            decks=decks,
            deck_on_fraction=law.tables.structures.deck.on_fraction,
            deck_edge_m=law.tables.structures.deck.edge_m,
            deck_under_m=law.tables.structures.deck.under_m,
            # 10-01k Q1 (#162): a FEET-verdict post base over a graded apron
            # is seated by baking its own TILT, capped by this
            seat_tilt_max_deg=float(
                law.tables.structures.placement.seat_tilt_max_deg),
            # RULINGS 2026-10-14p (1) (#708): a shared frame tilts as one, gently
            frame_tilt_max_deg=float(
                law.tables.structures.placement.frame_tilt_max_deg),
            # 14g (2)/(3): an authored placement our ground asks nothing of
            # is kept (an AGL row stays AGL; a split that moves nothing is not made)
            authored_keep_tol_m=float(
                law.tables.structures.placement.authored_keep_tol_m),
            sink_buried_m=float(law.tables.structures.placement.sink_buried_m),
            # #1908: a free-standing column stands on its own foot
            free_column=_fcol.law_of(law.tables.structures.placement),
            # jetway-strip spec §4 (C17): the riders' population and strips
            jetway_strips=jetway_strips,
            # a CLAMPED GATE is a clamp within D of the rider (#31)
            jetway_strip_m=float(law.tables.emit.design.jetway_strip_m),
            drape=drape, drape_law=drape_law, tile=(tile.lat, tile.lon),
            # RULINGS 2026-11-10i (#1977): approach-light sets off runway ends
            runway_ends=tuple(((_gd or {}).get("provenance") or {})
                              .get("runway_ends") or ()),
            approach_reach_m=float(law.tables.runway_ends.approach_reach_m),
            approach_heading_deg=float(law.tables.runway_ends.peer_parallel_deg),
            facade_surface=_facade_surface(mesh_sample, dump, target_root, _surface),
            agp_surface=_agp_surface(mesh_sample, dump, target_root, _surface),
            shell_surface=_shell_surface(mesh_sample, plan_, _surface),
            sink_surface=_sink_surface(
                mesh_sample, dump, target_root,
                float(law.tables.structures.placement.sink_buried_m),
                _surface),
            # #2090 A6: every follower lifted to its published datum
            agp_groups=(None if _gd is None else _agp_published(_gd)),
            engine_version=_engine_version(), law_digest=digest,
            write_cuts=bool(write_enabled and not measure_only),
            # §9a (#2063 round 3, RULINGS 2026-11-13y (5)): an object 2 m
            # clear of everything stands on its lowest contact feet
            motion_step_m=float(law.tables.emit.cockpit.motion_step_m),
            isolated_span_max_m=float(
                law.tables.structures.placement.group_span_max_m),
            isolated_foreign=tuple(foreign),
            isolated_base_min_fraction=float(
                law.tables.structures.placement.isolated_base_min_fraction),
            # §9a I9 (#2074): a ground sheet keeps today's seat
            isolated_sheet_max_aspect=float(
                law.tables.structures.placement.isolated_sheet_max_aspect),
            # #1837: a stock MSL row on an OBJECT / AGL frame rides it
            ground_rider_law=_gfr.law_of(law.tables.structures.placement),
            # #2110 R3 (RULINGS 2026-11-16k/u/v): touching buildings, one seat
            touch_seat=_tseat.law_of(law.tables.structures.placement),
            # #2144 P2: a deck touching buildings at two levels is warped
            deck_warp=_dprof.law_of(law.tables.structures),
            # RULINGS 2026-11-19j: a placement split only past the ground bar
            split_bar=_sbar.law_of(law.tables.structures.placement),
            # RULINGS 2026-11-18c: a floor frame's deck seated by its end lines
            floor_deck_ends=_fde.law_of(law.tables.structures))
    _pulse.clear()
    c = dict(plan.counts())
    # §6's CLASSES ride out with the counts (lane v2planfix): they are the
    # only reading that says whether the pads and rims above were seen at
    # all — with none, every body reads ``class_other``.
    c.update({k: int(v) for k, v in ss.counts.items() if k.startswith("class_")})
    # #1252: the sibling packs' rows on this plan's re-seated decks
    from . import sibling_stage as _sib
    siblings = (_sib.plans(plan, dump, _surface, tile,
                           law.tables.structures.rebake.elevated_base_m)
                if plan_key in ("", plan_.icao) and _copy.copy_dir() is None
                else [])
    c["sibling_packs"] = len(siblings)
    # #2144 P1: the overlay packs' deck chains near this airport
    from . import chain_stage as _chain
    chains = (_chain.plans(plan, lambda box: _widened(mesh_sample, box, _surface), tile,
                           plan_.pack_root)
              if plan_key in ("", plan_.icao) else [])
    c["overlay_chain_packs"] = len(chains)
    c["overlay_chain_rows"] = sum(len(s.msl_seats) for s in chains)
    c["sibling_deck_riders"] = sum(len(s.msl_seats) for s in siblings)
    return _PlanHalf(plan_, plan, files, c, siblings, chains, _gd, target_root,
                    cache, digest, pack_name, _ground,
                    getattr(mesh_sample, "bounds", None))


def _write_half(half: _PlanHalf, law, tile, patch_dir: str, write_enabled: bool,
                measure_only: bool, *, omit: _t.Sequence = (),
                plan_key: str = "") -> dict:
    """:func:`_place_objects`' writing half: the pack (and its sibling and
    overlay packs) written from ``half``; returns the counts."""
    import O4_UI_Utils as UI
    from auto_patch_v2.airport import placement_write as _pw

    from . import chain_stage as _chain
    from . import dsf_reader as _DSFR
    from . import pack_copy as _copy
    from . import sibling_stage as _sib
    plan_, plan, files, c = half.plan_, half.plan, half.files, half.counts
    siblings, chains, _gd = half.siblings, half.chains, half.graded
    target_root, cache, digest = half.target_root, half.cache, half.digest
    pack_name = half.pack_name
    if not write_enabled or measure_only:
        UI.vprint(1, f"  [v2 placement] {plan_.icao}: MEASURE ONLY — "
                     f"{c['conversions']} conversion(s), {c['splits']} split(s) into "
                     f"{c['bodies']} body file(s), {c['kept']} kept; nothing written")
        return c
    from auto_patch_v2.airport import pack_access as _pa
    from auto_patch_v2.airport.backup_state import SUPERSEDED_INFIX as _BS_SUPERSEDED
    from auto_patch_v2.airport.backup_state import UNRECOGNISED_INFIX as _BS_UNRECOGNISED
    from auto_patch_v2.airport.backup_state import BackupUnproven

    from . import user_seat_stage as _hand
    # #1884: a body standing on a neighbour tile is written in that tile's
    # DSF of the pack (``tile_route``), in the SAME write as this one's
    # spec 2123 (RULINGS 2026-11-16y): the GENERATED decks and road
    # bridges the patch published, written in the same pack write
    gen = _generated_recipe(_gd, target_root, plan_.icao, law, plan_key, patch_dir,
                            read_dump=lambda p, _c=cache: _DSFR.ensure_dsf_text_path(p, _c))
    try:
        res = _pw.apply_routed(
            plan, files, _DSFR._dsftool_path() or "DSFTool",
            here=(tile.lat, tile.lon),
            say=lambda t, _i=plan_.icao: UI.vprint(1, f"  [v2 placement] {_i}: {t}"),
            patch_dir=patch_dir,
            allow_live_install=_copy.write_guard(target_root),
            refresh_dump=lambda p, _c=cache: _DSFR.ensure_dsf_text_path(p, _c),
            engine_version=_engine_version(), law_digest=digest, omit=omit,
            plan_key=plan_key, seats=_hand.file_seats(patch_dir, plan.icao, plan_key),
            gen_recipe=gen, guest_ground=_guest_mark(half, tile))
    except (BackupUnproven, TimeoutError, _pa.PackReadOnlyError) as exc:
        # TimeoutError: another write of the pack held its lock (``pack_lock``);
        # PackReadOnlyError: its folders are read-only (#2174), said at once
        # §12a (4): ONE line, at verbosity 0.  NOTHING in the pack was
        # touched — not the DSF, not an object, not a cut file: a pack
        # half-written against a DSF we may not touch is torn geometry.
        UI.vprint(0, f'  [v2 placement] PACK NOT TOUCHED: "{pack_name}" — '
                     f'{exc}')
        return {}
    # §12a (4): ONE line per pack per build when the rule had to act;
    # NOTHING on the normal path (D3 / D4, O1 / O2).
    _adopted = list(res.restore.adopted)
    _unproven = list(res.restore.unproven)
    for _guest in res.guests:              # #1884: a neighbour DSF's write
        for note in _guest.notes:
            UI.vprint(0, f'  [v2 placement] PACK UPDATED: "{pack_name}" — {note}')
    if res.dsf is not None:
        for note in res.dsf.notes:
            UI.vprint(0, f'  [v2 placement] PACK UPDATED: "{pack_name}" — {note}')
        if res.dsf.composed_airports:
            # #25: one pack DSF serving two airports (TNCM + TFFG) — the
            # sibling's recorded edits were re-applied beside this one's
            UI.vprint(1, f"  [v2 placement] {plan_.icao}: "
                         f"{os.path.basename(res.dsf.dsf_path)} also carries "
                         f"{', '.join(res.dsf.composed_airports)} — their "
                         f"recorded placements were re-applied with this "
                         f"airport's"
                         + (f"; {len(res.dsf.orphaned_bodies)} orphaned body "
                            f"file(s) removed" if res.dsf.orphaned_bodies
                            else ""))
    if res.dsf is not None:
        _hand.say_seated(plan_.icao, res.dsf)
    if gen is not None:
        _generated_tile_line(gen, (tile.lat, tile.lon), plan_.icao)
        _generated_apt(gen, target_root, plan_.icao)
    if _adopted or _unproven:
        UI.vprint(0, f'  [v2 placement] PACK UPDATED: "{pack_name}" — '
                     f'{len(_adopted)} file(s) of yours were kept as installed '
                     f'(their old backups are now *{_BS_SUPERSEDED}<date>)'
                     + (f'; {len(_unproven)} object(s) could not be proven and '
                        f'their bytes were kept as *{_BS_UNRECOGNISED}<date>'
                        if _unproven else ''))
    UI.vprint(1, f"  [v2 placement] {plan_.icao}: "
                 f"{len(res.restore.restored)}/{len(res.restore.backups)} object(s) "
                 f"restored from .anchor_bak, {c['conversions']} placement(s) "
                 f"converted to on-ground, {c['splits']} split into "
                 f"{len(res.files_written)} body file(s), {c['kept']} kept whole; "
                 f"DSF rewritten (backup {os.path.basename(res.dsf.backup_path)}, "
                 f"round trip {'ok' if res.dsf.report.ok else 'FAILED'}), dump cache "
                 f"{'refreshed' if res.dump_refreshed else 'not refreshed'} -> "
                 f"{os.path.basename(res.plan_path)}")
    for _a in getattr(plan, "agp_seats", ()):                       # #2090
        UI.vprint(1, f"  [v2 placement] {plan_.icao}: .agp row {_a.index} "
                     f"{_a.resource} lifted {_a.lift_m:+.2f} m (ground "
                     f"{_a.ground_z:.2f} -> datum {_a.need_z:.2f}) to meet row "
                     f"{_a.governor} at its connector floor")
    if plan.facade_seats:
        UI.vprint(1, f"  [v2 placement] {plan_.icao}: {len(plan.facade_seats)} "
                     f"graded facade(s) lowered onto their drawn ground "
                     f"(deepest {min(f.drop_m for f in plan.facade_seats):+.2f} m)")
    out = dict(res.counts)
    out.update({k: v for k, v in c.items() if k.startswith("class_")})
    out.update({k: v for k, v in dict(plan.provenance.counts).items()
                if k.startswith(("graded_facade", "agp_"))})
    out["packs_written"] = 1
    if siblings:
        out["sibling_packs_written"] = _sib.write(
            siblings, patch_dir, _DSFR._dsftool_path() or "DSFTool",
            engine_version=_engine_version(), law_digest=digest)
        out["sibling_deck_riders"] = c["sibling_deck_riders"]
    if chains:
        out["overlay_chain_packs_written"] = _chain.write(
            chains, patch_dir, _DSFR._dsftool_path() or "DSFTool",
            engine_version=_engine_version(), law_digest=digest)
        out["overlay_chain_rows"] = c["overlay_chain_rows"]
    return out


# ── #412 2b: a tile's later airports PLANNED AHEAD ───────────────────────
#
# The stage places a tile's airports one after another, each airport's
# write in the tile's order (unchanged).  Their PLAN halves
# (:func:`_plan_half`: minutes of reading and planning each — KATL's tile
# 294 s + 115 s, CYYZ's 46 + 49 + 84 s) depend on one another only where
# one airport's write changes a file another's plan reads.  So the later
# airports' plan halves are computed AHEAD, each in a worker process on a
# machine slot (``slot_gated_pool``: never more than the session's free
# slots), while this process places the first.  When the loop reaches an
# airport its worker's half is TAKEN only if it is the half this process
# would compute: the same plan, the same sibling outlines, key and write
# arms, and every file the worker opened unchanged since (size and mtime)
# and none modified after the worker started (what it read was never
# mid-write).  Anything else — a worker not started yet, failed, or a
# file another airport wrote — and the half is computed here, as before.


def _ahead_tile(tile) -> _t.Any:
    """The tile attributes a plan half reads, picklable."""
    import types
    return types.SimpleNamespace(
        lat=int(tile.lat), lon=int(tile.lon),
        build_dir=getattr(tile, "build_dir", ""),
        custom_build_dir=getattr(tile, "custom_build_dir", "") or "",
        airport_elevation_inset_feather_m=getattr(
            tile, "airport_elevation_inset_feather_m", 60.0))


def _plan_sha(plan_) -> str:
    """The identity of a rebake plan: its JSON's sha256."""
    import hashlib
    return hashlib.sha256(plan_.to_json().encode("utf-8")).hexdigest()


def _ahead_jobs(plans: _t.Sequence[str], screens: _t.Mapping, patch_dir: str,
                mesh_path: str, tile, *, write_enabled: bool, measure_only: bool,
                sib_outlines: _t.Mapping, reuse) -> list[dict]:
    """The airports worth planning ahead: every plan but the first (this
    process starts on it at once), less the ones the loop will skip and
    those its reuse record would serve."""
    from . import config as _cfg
    if not _cfg.PARALLEL_AIRPORTS or len(plans) < 2:
        return []
    import O4_Airport_Fit as AIRPORT_FIT
    import O4_UI_Utils as UI
    from auto_patch_v2.model import rebake as _rb

    from . import guest_stage as _guests
    from . import selection as _SELECTION
    custom = _custom_patch_airports(patch_dir)
    jobs = []
    for plan_path in plans[1:]:
        icao = _plan_icao(plan_path)
        if (icao in custom or not AIRPORT_FIT.fits(tile, icao)
                or _SELECTION.auto_patch_not_applied(tile, icao, patch_dir=patch_dir,
                                                     edited_ok=True)):
            continue
        foreign = tuple(o for p, ol in sorted(sib_outlines.get(icao, {}).items())
                        if p != plan_path for o in ol)
        if reuse is not None and os.path.isfile(plan_path):
            try:
                with open(plan_path, encoding="utf-8") as fh:
                    plan_ = _rb.RebakePlan.from_json(fh.read())
                recipe = _reuse_recipe(
                    reuse, plan_, tile, patch_dir, writes=(write_enabled, measure_only),
                    omit=(), foreign=foreign, neighbours=_guests.neighbour_marks(
                        tile, _sampler_bounds(plan_, patch_dir)))
                if recipe is not None and reuse.would_serve(
                        icao, _reuse_folder(plan_), recipe):
                    continue
            except Exception:                   # noqa: BLE001 — planned ahead
                pass
        jobs.append({"plan_path": plan_path, "screen": screens.get(plan_path),
                     "icao": icao, "key": _plan_key(plan_path),
                     "patch_dir": patch_dir, "mesh_path": mesh_path,
                     "tile": _ahead_tile(tile), "write_enabled": write_enabled,
                     "measure_only": measure_only, "foreign": foreign,
                     "verbosity": UI.verbosity})
    return jobs


def _plan_ahead(job: dict) -> dict:
    """THE WORKER: one airport's plan half, its console lines and the
    files it opened (``reads``: ``{path: (size, mtime_ns)}`` of the plan
    half's window; ``opened``: every file, the plan's own reading too)."""
    import contextlib
    import io
    import pickle

    import O4_UI_Utils as UI
    from auto_patch_v2.airport import file_witness as _fw
    UI.verbosity = job["verbosity"]
    out: dict = {"start_ns": time.time_ns(), "half": None, "plan_sha": None,
                 "error": None, "reads": {}, "written": [], "opened": {}}
    buf = io.StringIO()
    every = _fw.FileRecorder(writes=True)
    every.recording(True)
    try:
        with contextlib.redirect_stdout(buf):
            _plan_ahead_half(job, out)
        pickle.dumps(out["half"])     # an unpicklable half fails HERE, named
    except Exception as exc:                    # noqa: BLE001 — computed in the loop
        out["half"] = None
        out["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        every.recording(False)
    out["lines"] = buf.getvalue().splitlines()
    out["elapsed_s"] = (time.time_ns() - out["start_ns"]) / 1e9
    out["opened"] = every.record()
    out["written"] = sorted(set(out["written"]) | set(every.written()))
    return out


def _plan_ahead_half(job: dict, out: dict) -> None:
    """:func:`_plan_ahead`'s body: the plan read as the loop reads it,
    then :func:`_plan_half` in its own recording window (the reuse's)."""
    from auto_patch_v2.airport import file_witness as _fw
    from auto_patch_v2.airport import object_plan as _oplan
    from auto_patch_v2.airport import rebake_screen as _rscreen
    from auto_patch_v2.law import Law
    from auto_patch_v2.model import rebake as _rb
    law = Law.for_airport(job["icao"])
    if job["screen"]:
        plan_ = _oplan.read_ahead(_rscreen.read(job["screen"]), job["plan_path"],
                                  job["patch_dir"], law)
    else:
        with open(job["plan_path"], encoding="utf-8") as fh:
            plan_ = _rb.RebakePlan.from_json(fh.read())
    # the loop's own skip: no half for an airport it never places (a
    # half's pack copy would clone a pack nothing writes)
    if plan_ is None or (not plan_.units
                         and not _generated_in(job["patch_dir"], job["icao"])):
        return
    out["plan_sha"] = _plan_sha(plan_)
    rec = _fw.FileRecorder(writes=True)
    rec.recording(True)
    try:
        sample = mesh_placement_sampler(job["mesh_path"],
                                        _sampler_bounds(plan_, job["patch_dir"]))
        half = _plan_half(plan_, law, sample, job["tile"], job["patch_dir"],
                          job["write_enabled"], job["measure_only"],
                          plan_key=job["key"], foreign=job["foreign"])
    finally:
        rec.recording(False)
    if half is not None:
        read = getattr(half.ground, "marks_read", None)
        half.ground = read() if read is not None else {}
    out["half"] = half
    out["reads"] = rec.record()
    out["written"] = rec.written()


def _ahead_init(siblings: int, live) -> None:
    """The worker's initializer: dies with the tile's process, and its own
    work pools share the machine with the tile's other plans."""
    from auto_patch_v2.airport import pool as _v2_pool
    _v2_pool.exit_with_parent()
    _v2_pool.set_share(siblings, live)


class _Ahead:
    """The plans computed ahead for one run of the stage (module note)."""

    def __init__(self, jobs: list[dict]) -> None:
        import threading
        self._jobs = {j["plan_path"]: j for j in jobs}
        self._wanted = set(self._jobs)
        self._started: set[str] = set()
        self._done: dict[str, dict] = {}
        self._executors: list = []
        self._cond = threading.Condition()
        self._thread = None

    def start(self) -> "_Ahead":
        """Start the pool's thread (workers start as slots are granted)."""
        import threading
        if self._jobs:
            self._thread = threading.Thread(target=self._run, daemon=True,
                                            name="object-stage-ahead")
            self._thread.start()
        return self

    def _run(self) -> None:
        import concurrent.futures as _cf
        import multiprocessing as _mp

        import O4_Machine_Slots as _SLOTS

        from . import config as _cfg
        from . import slot_gated_pool as _GATED
        jobs = list(self._jobs.values())
        try:
            ctx = _mp.get_context("spawn")
            width = min(_cfg.parallel_airports_worker_count(len(jobs)),
                        _SLOTS.ensure_session()[1])
            live = ctx.Value("i", 0)

            def start(job):
                with self._cond:
                    wanted = job["plan_path"] in self._wanted
                    if wanted:
                        self._started.add(job["plan_path"])
                with live.get_lock():
                    live.value += 1
                if not wanted:          # the loop passed it since the poll
                    fut = _cf.Future()
                    fut.set_result({"half": None, "error": "not wanted"})
                    return None, fut
                ex = _cf.ProcessPoolExecutor(max_workers=1, mp_context=ctx,
                                             initializer=_ahead_init,
                                             initargs=(width + 1, live))
                self._executors.append(ex)
                return ex, ex.submit(_plan_ahead, job)

            def done(job, fut):
                with live.get_lock():
                    live.value -= 1
                try:
                    r = fut.result()
                except Exception as exc:        # noqa: BLE001 — a worker died
                    r = {"half": None, "error": f"worker: {exc}"}
                with self._cond:
                    self._done[job["plan_path"]] = r
                    self._cond.notify_all()

            def teardown(ex, fut, job):
                if ex is not None:
                    _stop_executor(ex)

            _GATED.run(jobs, width=width, start=start, on_done=done,
                       teardown=teardown,
                       label=lambda job: "airport %s objects" % job["icao"],
                       drop=lambda job: job["plan_path"] not in self._wanted)
        except Exception as exc:                # noqa: BLE001 — the loop computes
            import O4_UI_Utils as UI
            UI.vprint(1, f"  [v2 rebake] planning ahead stopped ({exc})")
        finally:
            with self._cond:
                self._wanted.clear()
                for p in self._started - set(self._done):
                    self._done[p] = {"half": None, "error": "planning ahead stopped"}
                self._cond.notify_all()

    def take(self, plan_path: str, plan_, plan_key: str, foreign: _t.Sequence,
             write_enabled: bool, measure_only: bool) -> "_PlanHalf | None":
        """The half computed ahead for ``plan_path`` if it is the one this
        process would compute now (module note), else ``None``."""
        import O4_UI_Utils as UI
        if plan_path not in self._jobs:
            return None
        with self._cond:
            self._wanted.discard(plan_path)
            if plan_path not in self._started:
                return None
            while plan_path not in self._done:
                self._cond.wait(5.0)
            r = self._done.pop(plan_path)
        job = self._jobs[plan_path]
        why = _ahead_refusal(r, job, plan_, plan_key, foreign, write_enabled,
                             measure_only)
        if why:
            UI.vprint(1, f"  [v2 rebake] {job['icao']}: plan computed ahead not "
                         f"used ({why}); planned here")
            return None
        for line in r.get("lines") or ():
            UI.vprint(0, line)
        UI.vprint(1, f"  [v2 rebake] {job['icao']}: plan computed ahead in a "
                     f"worker ({r.get('elapsed_s', 0.0):.1f} s)")
        from auto_patch_v2.airport import file_witness as _fw
        _fw.note(r["reads"], r["written"])
        return r["half"]

    def close(self) -> None:
        """Drop every plan not yet started and stop the running workers."""
        with self._cond:
            self._wanted.clear()
            self._cond.notify_all()
        for ex in list(self._executors):
            _stop_executor(ex, deadline_s=0.0)
        if self._thread is not None:
            self._thread.join(timeout=60.0)


def _stop_executor(ex, deadline_s: float = 20.0) -> None:
    """A single-worker executor shut down on a deadline, never by an
    unbounded join: its worker is given ``deadline_s`` to exit, then
    terminated, then killed (``driver._teardown_pool``'s rule, for one)."""
    procs = list((getattr(ex, "_processes", None) or {}).values())
    try:
        ex.shutdown(wait=False, cancel_futures=True)
    except Exception:                           # noqa: BLE001
        pass
    end = time.monotonic() + deadline_s
    for proc in procs:
        try:
            proc.join(max(0.0, end - time.monotonic()))
            if proc.is_alive():
                proc.terminate()
                proc.join(2.0)
            if proc.is_alive():
                proc.kill()
                proc.join(5.0)
        except Exception:                       # noqa: BLE001
            pass


def _ahead_refusal(r: dict, job: dict, plan_, plan_key: str, foreign: _t.Sequence,
                   write_enabled: bool, measure_only: bool) -> str:
    """Why a half computed ahead is NOT the half the loop would compute
    now, or ``""``."""
    if r.get("error"):
        return r["error"]
    if r.get("half") is None:
        return "nothing planned"
    if (plan_key, tuple(foreign), bool(write_enabled), bool(measure_only)) != (
            job["key"], tuple(job["foreign"]), bool(job["write_enabled"]),
            bool(job["measure_only"])):
        return "its sibling outlines or write arms differ"
    if r.get("plan_sha") != _plan_sha(plan_):
        return "the plan differs"
    from auto_patch_v2.airport.file_witness import _stamp
    written = set(r.get("written") or ())
    for path, stamp in (r.get("opened") or {}).items():
        now = _stamp(path)
        if now != (tuple(stamp) if stamp is not None else None):
            return f"file changed since: {path}"
        if now is not None and now[1] >= r["start_ns"] and path not in written:
            return f"file written while it was read: {path}"
    return ""


def _pack_writable_now(pack_root: str, tile) -> bool:
    """The object stage may write ``pack_root``: not one it would write
    (``adjust_stage.writes_pack``: absent, disabled, X-Plane's own — its
    own refusals below name it), or one ``pack_readonly.gate`` lets
    through (writable, or made writable by the user's answer)."""
    from auto_patch_v2.airport import pack_readonly as _ro

    from . import adjust_stage as _adjust
    return (not _adjust.writes_pack(pack_root)
            or _ro.gate(pack_root, tile.lat, tile.lon))


def _generated_in(patch_dir: str, icao: str) -> bool:
    """Did the airport's patch publish a generated deck or road bridge
    (spec 2123: the graded surface's ``generated``)?"""
    import json

    from auto_patch_v2.model.rebake import graded_surface_path
    try:
        with open(graded_surface_path(patch_dir, icao), encoding="utf-8") as fh:
            gen = (json.load(fh).get("provenance") or {}).get("generated") or {}
    except (OSError, ValueError):
        return False
    return bool(gen.get("decks") or gen.get("road_bridges"))


def _generated_recipe(graded_doc, target_root: str, icao: str, law, plan_key: str,
                      patch_dir: str = "", read_dump=None):
    """The airport's generated decks / road bridges as a write recipe
    (``generated_pack.recipe``), ``None`` for a companion plan or a patch
    that published none (the record's recipe is then kept as it is).
    #2140: an installed package's record of this very publication
    (``generated_record.installed_recipe``) is the recipe as it is: the
    generator does not run.  ``read_dump(dsf path)``: the pack DSF's text
    dump (the stage's cache), for the pack author's art on each deck (#2183)."""
    import O4_UI_Utils as UI
    from auto_patch_v2.airport import apt_flatten as _af
    from auto_patch_v2.airport import generated_pack as _gen

    from . import agp_reader as _agp
    if plan_key not in ("", icao) or not graded_doc:
        return None
    pub = (graded_doc.get("provenance") or {}).get("generated")
    if pub is None:
        return None
    from auto_patch_v2.airport import generated_record as _grec
    rec = _grec.installed_recipe(patch_dir, icao, pub, _af.apt_dat_of(target_root))
    if rec is not None:
        UI.vprint(1, f"  [v2 placement] {icao}: generated decks / road bridges from "
                     f"the installed package ({len(rec.get('decks') or ())} object(s), "
                     f"{len(rec.get('chains') or ())} road chain(s))")
        return rec
    try:
        rec = _gen.recipe(pub, _af.apt_dat_of(target_root), icao, law,
                          resolve_library=_agp.resolve_library_path, read_dump=read_dump)
    except Exception as exc:                     # never fails the pack
        UI.vprint(0, f"  [v2 placement] {icao}: the generated decks / road bridges "
                     f"could not be made ({exc}); none written")
        return None
    for note in rec.get("notes") or ():
        UI.vprint(1, f"  [v2 placement] {icao}: generated {note}")
    return rec


def _generated_tile_line(rec, tile, icao: str) -> None:
    """#2178: which of the generated objects / road chains this tile's DSF
    carries (``generated_tile.for_tile``); one line, only for an airport
    whose structures reach another tile."""
    import O4_UI_Utils as UI
    from auto_patch_v2.airport import generated_tile as _gt
    from auto_patch_v2.airport.split_guard import box_of_tile
    mine, n = _gt.for_tile(rec, box_of_tile(tile))
    if any(n.values()):
        UI.vprint(1, f"  [v2 placement] {icao}: generated: {len(mine['decks'])} deck "
                     f"object(s) and {len(mine['chains'])} road chain(s) in this tile's "
                     f"DSF; {n['decks_other_tile']} deck object(s) and "
                     f"{n['chains_other_tile']} road chain(s) are another tile's"
                     + (f", {n['chains_clipped']} chain(s) clipped at the tile edge"
                        if n["chains_clipped"] else ""))


def _generated_apt(rec, target_root: str, icao: str) -> None:
    """The apt.dat half of the generated structures: their regions cut out
    of the airport's block (``apt_flatten.write_regions``), recorded and
    undone by Restore originals.  One line; never raises into the build."""
    import O4_UI_Utils as UI
    from auto_patch_v2.airport import apt_flatten as _af
    from auto_patch_v2.airport import generated_pack as _gen
    apt = _af.apt_dat_of(target_root)
    regions = _gen.regions_of(rec)
    if not apt or (not regions and not os.path.isfile(apt + _af.EDITS_SUFFIX)):
        return
    try:
        state, dropped = _af.write_regions(apt, icao, regions)
    except (OSError, ValueError) as exc:
        UI.vprint(0, f"  [v2 placement] {icao}: the apt.dat could not be cut for the "
                     f"generated structures ({exc}); it is as it was")
        return
    if state == "unchanged":
        UI.vprint(1, f"  [v2 placement] {icao}: apt.dat: already cut for the "
                     f"{len(regions)} region(s) of the generated decks / road bridges "
                     f"(written once per airport); nothing written")
    elif state:
        UI.vprint(1, f"  [v2 placement] {icao}: apt.dat: {len(regions)} region(s) cut "
                     f"for the generated decks / road bridges, {len(dropped)} line "
                     f"piece(s) dropped (redrawn on the decks); the original is kept as "
                     f"apt.dat.anchor_bak")


def _engine_version() -> str:
    try:
        from . import provenance as _prov
        return str(_prov.engine_version() or "")
    except Exception:
        return ""


def restore_stopped_build(build_dir: str, lat: int, lon: int) -> list:
    """A BUILD THAT DID NOT COMPLETE PUTS THE SCENERY PACKS BACK (owner
    decision 2026-10-12, #598): every pack file the object stage of that
    build rewrote is as it was BEFORE the build — the seating that
    matches the scenery still active, not the pristine pack.  Called
    when a build is stopped, and before a tile's next build when the last
    one was killed (``pack_journal``).

    Returns one sentence per pack that could NOT be put back (also said
    as a warning); silent and read-free when the build rewrote no pack.
    Never raises."""
    import O4_File_Names as FNAMES
    import O4_UI_Utils as UI
    from auto_patch_v2.airport import pack_journal as _pj
    unproven: list = []
    try:
        tile_name = FNAMES.short_latlon(lat, lon)
        if not _pj.pending(build_dir, tile_name):
            return unproven
        from . import pack_copy as _copy
        done = _pj.replay(build_dir, tile_name,
                          allow_live_install=_copy.copy_dir() is None)
        for out in done:
            pack = os.path.basename(os.path.normpath(out.pack_root))
            if out.state == _pj.UNPROVEN:
                text = (f"The scenery pack {pack} was changed by the build "
                        f"that did not finish and could not be put back as "
                        f"it was: {out.reason} Its objects may float or "
                        f"sink until the tile is built again.")
                unproven.append(text)
                UI.loud_warning("   " + text)
            else:
                UI.vprint(0, f"  [v2 rebake] pack {pack} "
                             f"{os.path.basename(out.dsf_path)} is back as it "
                             f"was before the build that did not finish")
    except Exception as exc:
        text = (f"The scenery packs changed by the build that did not finish "
                f"could not be put back as they were ({exc}). Their objects "
                f"may float or sink until the tile is built again.")
        unproven.append(text)
        UI.loud_warning("   " + text)
        UI.vprint(2, traceback.format_exc())
    return unproven


def discard_pack_journal(build_dir: str, lat: int, lon: int) -> None:
    """The build COMPLETED: its pack writes stand (#598)."""
    import O4_File_Names as FNAMES
    from auto_patch_v2.airport import pack_journal as _pj
    _pj.discard(build_dir, FNAMES.short_latlon(lat, lon))


def _pack_journalled(stage):
    """The object stage of one tile's build, with the pack files it
    rewrites kept as they were until the build completes (#598): a
    journal an earlier build left is that build never completing — it is
    put back first — and every pack write of ``stage`` is journalled."""
    import functools

    @functools.wraps(stage)
    def journalled(tile, **kwargs) -> dict:
        import O4_File_Names as FNAMES
        from auto_patch_v2.airport import pack_journal as _pj
        restore_stopped_build(tile.build_dir, tile.lat, tile.lon)
        _pj.begin(tile.build_dir, FNAMES.short_latlon(tile.lat, tile.lon))
        try:
            return stage(tile, **kwargs)
        finally:
            _pj.end()
    return journalled


@_pack_journalled
def rebake_after_mesh(tile, failed: "list | None" = None) -> dict:
    """Run the PLACEMENT stage for every airport v2 patched on ``tile``
    against the mesh just built (see the section comment).  Never raises
    (the mesh hook wraps it too); returns the counts for the summary.
    ``failed``: appended one row per airport (or the whole stage) whose
    objects were NOT fitted (#2186) — ``O4_Object_Stage.run`` publishes
    them as the tile's warnings."""
    return _object_stage(tile, failed=failed)


def _object_stage(tile, only: "frozenset[str] | None" = None,
                  failed: "list | None" = None) -> dict:
    """:func:`rebake_after_mesh`'s stage.  ``only``: the airports a
    neighbour's build re-seats (#2129, ``guest_stage.reseat_guests``) —
    their plans (main and companions) alone run, never served from the
    reuse, with no unpatched-airport restore, no re-seat of its own and no
    tile-wide adjust step (they are the build that asked's).  ``failed``:
    see :func:`rebake_after_mesh` (a list the stage only appends to)."""
    failed = [] if failed is None else failed
    import glob

    import O4_File_Names as FNAMES
    import O4_UI_Utils as UI
    from auto_patch_v2.law import Law
    from auto_patch_v2.model import rebake as _rb

    from .post_mesh import (
        _is_protected_scenery_root,
        _mesh_is_newer_than_alt,
        object_anchor_worklist_path,
    )

    counts = {"airports": 0, "airports_failed": 0, "packs_written": 0}
    # RULINGS 2026-10-12d, BEFORE every gate and every early return below:
    # an unpatched airport has no plan here (it was set aside with its
    # patch), a tile whose every airport failed has no plan at all, and
    # the placement loop would otherwise RE-APPLY the unpatched airport's
    # recorded edits when it writes a sibling served by the same DSF.
    # Silent and read-free when the tile has no unpatched airport.
    restored = (restore_unpatched_packs(tile) if only is None
                else {"restored": 0, "recomposed": 0})
    if restored["restored"] or restored["recomposed"]:
        counts["packs_restored"] = restored["restored"] + restored["recomposed"]
    # THE USER'S SWITCH IS A STAND-DOWN, NOT A MEASURE-ONLY ARM (owner
    # ruling RULINGS 2026-09-18a (3), BETA2 GEN-1; issue #42).  When the
    # user unchecks "Modify custom airports" the whole placement stage is
    # skipped: no pack DSF dump into the mod cache, no placement plan, no
    # ``[v2 placement]`` output.  The env arms further down
    # (``O4_PACK_WRITES=measure_only``, the ``DSF_OBJECT_REANCHOR`` kill
    # switch) exist precisely to KEEP the measurement while standing the
    # writes down, so they do NOT take this return.
    #
    # ISSUE #42, THE SECOND HALF: THE STAND-DOWN IS ALSO SILENT, AND IT
    # COMES FIRST.  The 09-18a arm sat BELOW the plan glob and the two
    # mesh tests, so a build with the box unchecked still printed
    # ``[v2 rebake] STALE MESH …`` (at verbosity 0, so always), ``[v2
    # rebake] mesh not found …``, or ``[v2 rebake] failed: …`` from the
    # wrapper when the worklist path itself raised — the owner's report on
    # build 350 ("if the box is not checked, nothing in the airport should
    # be modified, so why any ``[v2 rebake]`` lines?").  A stage that is
    # standing down reads no mesh, so it has nothing to say about one:
    # the gate is now the FIRST statement of the stage, above every other
    # read and every other print, and its own line is ``vprint(2)`` — the
    # console at default verbosity carries NO ``[v2 rebake]`` line at all,
    # while ``-v2`` still names the switch for anyone debugging.
    # PER AIRPORT since #2182 (``O4_Airport_Fit``): the stage stands down
    # whole only when no airport of the tile fits; an airport whose own
    # switch is off is skipped in the loop below, the others are placed.
    import O4_Airport_Fit as AIRPORT_FIT
    if not AIRPORT_FIT.any_fits(tile):
        UI.vprint(_STAND_DOWN_VERBOSITY,
                  "  [v2 rebake] modify_custom_airports is off — "
                  "placement stage skipped entirely (no pack is read, "
                  "dumped or written, no placement plan is computed)")
        return counts
    # THE PACKS THIS BUILD ASKED ABOUT (#1916, RULINGS 2026-11-09a (9)):
    # each placed airport's pack, then — once, in the ``finally`` below,
    # whatever return the stage takes — every other pack on the tile
    asked: set[str] = set()
    ahead = None
    try:
        patch_dir = os.path.dirname(object_anchor_worklist_path(tile))
        # RULINGS 2026-09-09w (3): the engine loads ITS OWN plan files only.
        # ``o4_v2_rebake_*.json`` also matched a tool's output beside them
        # (``tools/v2_rebake_replay.py`` writes ``o4_v2_rebake_<ICAO>.seat.
        # json``), which the loader then tried to read as a plan.
        # A SCREEN SIDECAR IS A PLAN NOT YET BUILT (owner RULINGS 2026-10-04x
        # (1)): the worklist is every plan file and every sidecar's plan,
        # in the plan files' own order.
        from auto_patch_v2.airport import object_plan as _oplan
        from auto_patch_v2.airport import rebake_screen as _rscreen
        found = glob.glob(os.path.join(patch_dir, "o4_v2_rebake_*.json"))
        screens = {p[:-len(".screen.json")] + ".json": p for p in found
                   if _oplan.SCREEN_NAME_RE.match(os.path.basename(p))}
        plans = sorted({p for p in found
                        if _PLAN_NAME_RE.match(os.path.basename(p))} | set(screens))
        if only is not None:
            # every plan of the airport (main + companions, whose outlines
            # block each other's isolated share, §9a): one decomposition
            plans = [p for p in plans if _plan_icao(p) in only]
        if not plans:
            return counts
        mesh_path = FNAMES.mesh_file(tile.build_dir, tile.lat, tile.lon)
        if not os.path.isfile(mesh_path):
            from . import guest_stage as _guests
            dsf = _guests.own_ground(tile, plans)
            if not dsf:
                UI.vprint(1, f"  [v2 rebake] mesh not found at {mesh_path}; placement skipped")
                failed.append(_not_fitted(
                    "", "", f"no mesh at {mesh_path} to fit the objects to"))
                return counts
            UI.vprint(0, f"  [v2 rebake] mesh not found at {mesh_path}; the tile's "
                         f"built DSF is its ground ({dsf})")
            mesh_path = dsf
        if not _mesh_is_newer_than_alt(tile, mesh_path):
            UI.vprint(0, "  [v2 rebake] STALE MESH: the mesh predates the tile's .alt — "
                         "placement SKIPPED; rebuild the mesh after the elevation step")
            failed.append(_not_fitted(
                "", "", "the mesh predates the tile's elevation (.alt)"))
            return counts
        # the user's switch stood the whole stage down above; what is left
        # here are the ENV arms, which keep the measurement
        measure_only = False
        # v1's engine-wide kill switch (``O4_DSF_OBJECT_REANCHOR=0`` "leaves
        # every pack byte-identical"; function-local import so tests drive
        # it): the placement plan is still built and reported — the
        # measurement is the product — but nothing is written.
        # THE LANE STAND-DOWN (owner ruling e9daef5 + the lane protocol;
        # measured 2026-09-15, RULINGS 2026-09-15av).  The write half
        # below targets the SERVING PACK, which lives in the owner's
        # X-Plane install — outside the shared data repo, so neither the
        # shared-repo write guard nor the harness's cache redirects ever
        # covered it.  Lane v2vmmcshore's harness TILE build of +22+113
        # rewrote the OWNER'S live VHHH pack DSF (6,390 placements) at
        # 11:49 and re-dumped it at 11:52, and the flag surfaced on a
        # DIFFERENT lane's concurrent build.  The harness sets
        # ``O4_PACK_WRITES=measure_only`` on every lane build; the APP
        # sets nothing and writes exactly as before, and an owner-
        # authorised ``--refresh-data pack_rebake`` clears it.  Measure-
        # only keeps the MEASUREMENT whole — the placement plan is still
        # built, classified and reported; only the writes stand down.
        if os.environ.get("O4_PACK_WRITES") == "measure_only":
            measure_only = True
            UI.vprint(0,
                "  [v2 rebake] LANE BUILD (O4_PACK_WRITES=measure_only): the "
                "placement plan is measured and recorded and NO pack file is "
                "written — a lane never mutates the owner's X-Plane install "
                "(RULINGS 2026-09-15av).  --refresh-data pack_rebake is the "
                "owner's act.")
        from .config import DSF_OBJECT_REANCHOR
        write_enabled = bool(DSF_OBJECT_REANCHOR)
        if not write_enabled:
            UI.vprint(1, "  [v2 rebake] DSF_OBJECT_REANCHOR is off — the placement plan "
                         "is measured and recorded, no pack file is written")
        written_packs: set[str] = set()
        ran_packs: set[str] = set()
        t_stage = time.monotonic()
        from . import guest_stage as _guests
        from . import pack_copy as _pack_copy
        # a pack-copy build always writes its copy (never served)
        reuse = (_stage_reuse(tile, mesh_path)
                 if _pack_copy.copy_dir() is None and only is None else None)
        if _pack_copy.copy_dir() is not None:
            UI.vprint(0, f"  [v2 rebake] PACK COPY (O4_PACK_WRITES="
                         f"{os.environ.get('O4_PACK_WRITES')}): placement writes "
                         f"go to the clone, never the installed pack")
        # §9a: each airport's plans' part outlines (main + companions), so
        # a sibling's parts block an isolated share; a companion's is read
        # here, the main plan's when it is built below (it sorts first)
        sib_outlines = _sibling_outlines(plans, screens)
        # #412 2b: the later airports' plan halves, computed ahead
        ahead = _Ahead(_ahead_jobs(
            plans, screens, patch_dir, mesh_path, tile, write_enabled=write_enabled,
            measure_only=measure_only, sib_outlines=sib_outlines, reuse=reuse)
            if only is None else []).start()
        for plan_path in plans:
            icao = "?"
            try:
                screen = plan_ = None
                if plan_path in screens:
                    screen = _rscreen.read(screens[plan_path])
                    icao = screen.icao
                else:
                    with open(plan_path) as fh:
                        plan_ = _rb.RebakePlan.from_json(fh.read())
                    icao = plan_.icao
                # A PLAN WHOSE PATCH IS NOT IN THIS MESH IS NEVER PLACED
                # (lane ``othhjunction``, #13/#15): the mode filter or a
                # boundary skip means the mesh was built WITHOUT the
                # airport's patch, and placing (splitting, rewriting the
                # pack DSF) against it seats objects on ground that is not
                # there.  ONE admission test, the patch ingest's own.  A
                # CUSTOM patch's airport is never placed: its pack is used
                # unmodified (owner RULINGS 2026-11-18k).  An
                # EDITED (``_edited``) patch IS the airport's patch in this mesh
                # (owner RULINGS 2026-11-03e, #1637, superseding 2026-10-15d
                # (5)): the pack is re-placed against the mesh just built —
                # the sampler below reads the user's terrain — and the
                # hand-set seats (#1703) are a layer of that write.
                from . import selection as _SELECTION
                not_applied = _SELECTION.auto_patch_not_applied(
                    tile, icao, patch_dir=patch_dir, edited_ok=True)
                if not_applied:
                    UI.vprint(0, f"  [v2 rebake] {icao}: placement SKIPPED — its "
                                 f"auto patch is not in this mesh ({not_applied})")
                    counts["airports_skipped_unapplied"] = \
                        counts.get("airports_skipped_unapplied", 0) + 1
                    continue
                if icao in _custom_patch_airports(patch_dir):
                    # RULINGS 2026-11-18k: restored and named in
                    # restore_unpatched_packs; nothing of it is placed
                    UI.vprint(1, f"  [v2 rebake] {icao}: {_CUSTOM_PATCH_LINE}")
                    counts["airports_custom_patch"] = \
                        counts.get("airports_custom_patch", 0) + 1
                    continue
                if not AIRPORT_FIT.fits(tile, icao):
                    # #2182: this airport's own switch is off — its pack
                    # is left as it is; the tile's other airports are not
                    UI.vprint(_STAND_DOWN_VERBOSITY,
                              f"  [v2 rebake] {icao}: modify_custom_airports "
                              f"is off for this airport — not placed")
                    counts["airports_fit_off"] = \
                        counts.get("airports_fit_off", 0) + 1
                    continue
                edited = _SELECTION.manual_patch_files_for(patch_dir, icao)
                if edited:
                    UI.vprint(0, f"  [v2 rebake] {icao}: your edited patch "
                                 f"{', '.join(edited)} is used — the pack's objects "
                                 f"are re-placed against this mesh, the ones you "
                                 f"set by hand at their elevation")
                law = Law.for_airport(icao)
                if screen is not None:
                    plan_ = _oplan.from_screen(
                        screen, plan_path, patch_dir, law, say=UI.vprint,
                        mod_cache_root=FNAMES.airport_mod_cache_root())
                    if plan_ is None:
                        counts["airports_skipped_stale_plan"] = \
                            counts.get("airports_skipped_stale_plan", 0) + 1
                        continue
                sib_outlines.setdefault(_plan_icao(plan_path), {})[plan_path] = \
                    _iso_outlines(plan_)
                # RULINGS 2026-11-11m (3): THE PACK'S AUTHOR SAID ITS
                # OBJECTS ARE FINAL (or already carry the fixes): nothing
                # of it is split, reseated or rewritten — the terrain is
                # still graded to the patch.  Before every pack read below.
                from tile_bundle import pack_dev as _dev
                frozen = _dev.frozen_reason(tile, icao, plan_.pack_root)
                if frozen:
                    UI.vprint(0, f"  [v2 rebake] {icao}: {frozen} — its objects "
                                 f"are left as they are")
                    counts["airports_objects_final"] = \
                        counts.get("airports_objects_final", 0) + 1
                    continue
                # #433: THE PACK'S MISSING ART, before its DSF is read or
                # rewritten — and whether or not anything is placed
                writes = bool(write_enabled and not measure_only
                              and _pack_copy.copy_dir() is None)
                # #2174: A READ-ONLY PACK IS ASKED ABOUT, before any of
                # its writes; Not now leaves it (and this airport) as is
                if writes and not _pack_writable_now(plan_.pack_root, tile):
                    counts["airports_read_only"] = \
                        counts.get("airports_read_only", 0) + 1
                    continue
                art = _art_stage(plan_, tile, writes=writes,
                                 place=bool(plan_.units))
                # #1360/#1916: ... and its adjustments — the old flat
                # forests, the draped photos, the apt.dat's flatten flag
                # (the placement write below re-applies what they record)
                from . import adjust_stage as _adjust
                _adjust.adjust_stage(plan_, tile, writes=writes, asked=asked)
                # #1707: ... and whether the user's "Optimise pack" applies
                from . import optimise_stage as _optimise
                _optimise.optimise_stage(plan_, tile, writes=writes)
                # #1978: ... and the vendor defects the health check
                # repairs (every later write re-applies the repair)
                from . import health_stage as _health
                _health.health_stage(plan_, tile, writes=writes)
                # spec 2123: an airport whose patch generated a deck or a road
                # bridge is written even with no pack unit to place
                if not plan_.units and not _generated_in(patch_dir, icao):
                    UI.vprint(1, f"  [v2 rebake] {icao}: no unit to place "
                                 f"({len(plan_.skipped)} resource(s) skipped at plan time)")
                    counts["airports"] += 1
                    continue
                if not os.path.isdir(plan_.pack_root) or \
                        _is_protected_scenery_root(plan_.pack_root):
                    UI.vprint(1, f"  [v2 rebake] {icao}: pack {plan_.pack_root} is not a "
                                 "writable Custom Scenery pack — placement skipped")
                    counts["airports"] += 1
                    continue
                # A DISABLED PACK IS NEVER REWRITTEN (owner RULINGS
                # 2026-09-18 17b/c: "its files are not rewritten"; §12a
                # (3) row 15).  v1 had this test (``object_rebake.py``
                # :1339) and the v2 write path had none, so a plan JSON
                # left beside the patch from before the user disabled a
                # pack would still have been classified, adopted,
                # restored and written.
                import O4_Scenery_Packs as _SP
                if not _SP.pack_enabled(plan_.pack_root):
                    UI.vprint(1, f"  [v2 rebake] {icao}: pack "
                                 f"{os.path.basename(os.path.normpath(plan_.pack_root))}"
                                 " is DISABLED in scenery_packs.ini — "
                                 "nothing is read, classified or written")
                    counts["airports"] += 1
                    continue
                omit = art.missing if art is not None and art.omit else ()

                # THE PLACEMENT PATH (11e (3); the ONLY object stage
                # since 2026-09-12s) — no seat is computed; served from
                # the airport's record when nothing it reads changed (#879)
                # ``ICAO`` or ``ICAO~k`` (a companion pack's plan): names the
                # placement plan written beside it
                key = _plan_key(plan_path)

                foreign = tuple(o for p, ol in sorted(
                    sib_outlines.get(_plan_icao(plan_path), {}).items())
                    if p != plan_path for o in ol)

                def _compute(plan_=plan_, law=law, omit=omit, key=key,
                             foreign=foreign, plan_path=plan_path):
                    half = ahead.take(plan_path, plan_, key, foreign,
                                      write_enabled, measure_only)
                    if half is not None:
                        return _write_half(half, law, tile, patch_dir, write_enabled,
                                           measure_only, omit=omit, plan_key=key)
                    return _place_objects(
                        plan_, law,
                        mesh_placement_sampler(mesh_path,
                                               _sampler_bounds(plan_, patch_dir)),
                        tile, patch_dir, write_enabled, measure_only,
                        omit=omit, plan_key=key, foreign=foreign)
                pc = {}
                served = reuse.reused if reuse is not None else 0
                try:
                    recipe = _reuse_recipe(reuse, plan_, tile, patch_dir,
                                           writes=(write_enabled, measure_only),
                                           omit=omit, foreign=foreign,
                                           neighbours=_guests.neighbour_marks(
                                               tile, _sampler_bounds(plan_, patch_dir)))
                    pc = (reuse.run(icao, _reuse_folder(plan_), recipe, _compute)
                          if recipe is not None else _compute())
                finally:
                    # #433: the art decision, finished with what the
                    # placement write did (a raise wrote nothing)
                    if art is not None and writes:
                        _art_after_place(art, plan_, tile, written=bool(
                            pc.get("packs_written")))
                counts["airports"] += 1
                for k, v in pc.items():
                    if k in ("packs_written",):
                        continue
                    counts["placement_" + k] = counts.get("placement_" + k, 0) + int(v)
                if pc.get("packs_written"):
                    written_packs.add(plan_.pack_root)
                    if reuse is None or reuse.reused == served:
                        ran_packs.add(plan_.pack_root)
            except FileNotFoundError:
                # a ground file (the .mesh) vanished mid-step (storage
                # offload, #2129): fail the step so step_inputs reruns it,
                # never a silently unplaced airport
                raise
            except Exception as exc:
                counts["airports_failed"] += 1
                failed.append(_not_fitted(
                    icao if icao != "?" else _plan_icao(plan_path),
                    _plan_pack(plan_), f"{exc}"))
                UI.vprint(0, f"  [v2 rebake] {icao}: placement failed ({exc}); "
                            f"continuing (a failed write leaves the pack as it was)")
                UI.vprint(2, traceback.format_exc())
        if only is None and write_enabled and not measure_only:
            # #2129: the guest rows other tiles' builds seated on another
            # ground than this mesh are re-seated by those tiles' plans
            for k, v in _guests.reseat_guests(tile, mesh_path,
                                                  failed=failed).items():
                counts[k] = counts.get(k, 0) + v
        counts["packs_written"] = len(written_packs)
        if reuse is not None:
            reuse.finish()
            counts["airports_reused"] = reuse.reused
            UI.vprint(1, f"  [v2 rebake] object stage: {reuse.reused} airport(s) "
                         f"reused, {reuse.ran} ran "
                         f"({time.monotonic() - t_stage:.1f} s)")
        for pr in sorted(ran_packs):
            UI.vprint(1, f"  [v2 rebake] pack {os.path.basename(pr)} was modified "
                         "(originals kept as .anchor_bak) — restart X-Plane, objects are cached")
    except Exception as exc:
        UI.vprint(1, f"  [v2 rebake] failed: {exc}")
        failed.append(_not_fitted("", "", f"{exc}"))
        UI.vprint(2, traceback.format_exc())
    finally:
        if ahead is not None:
            ahead.close()
        if only is None:
            from . import adjust_stage as _adjust
            from . import pack_copy as _pack_copy
            _adjust.tile_stage(tile, asked=asked, writes=(
                not _pack_stand_down(tile) and _pack_copy.copy_dir() is None))
    return counts


#: The catalogue code of an airport whose objects the stage did not fit
#: (#2186, ``O4_Tile_Failures``; a DEGRADED warning of a built tile).
NOT_FITTED_CODE = "pack_objects_not_fitted"


def _not_fitted(icao: str, pack: str, detail: str) -> dict:
    """One ``O4_Unpatched_Airports.record_degraded`` row: ``icao``'s
    objects (every airport's, when empty) were not fitted to the mesh."""
    row = {"code": NOT_FITTED_CODE, "detail": detail}
    if icao and icao != "?":
        row["airport"] = icao
    if pack:
        row["pack"] = pack
    return row


def _plan_pack(plan_) -> str:
    """The pack a failed plan writes, by folder name ("" when the plan
    never loaded)."""
    root = getattr(plan_, "pack_root", "") or ""
    return os.path.basename(os.path.normpath(root)) if root else ""


def reuse_enabled(environ=None) -> bool:
    """THE OBJECT STAGE REUSE'S SWITCH (#879): on unless
    ``O4_OBJECT_STAGE_REUSE=0`` (``object_stage_reuse.ENV_SWITCH``).  Read
    here, not in ``auto_patch_v2`` (which reads no environment), and handed
    to the reuse as ``on``."""
    from auto_patch_v2.airport.object_stage_reuse import ENV_SWITCH
    env = os.environ if environ is None else environ
    return str(env.get(ENV_SWITCH, "1")).strip() != "0"


def _stage_reuse(tile, mesh_path: str):
    """The object stage's reuse for this tile's run (#879,
    ``airport/object_stage_reuse``), or ``None`` when it cannot be set up
    (every airport then runs, as before)."""
    try:
        import O4_File_Names as FNAMES
        import O4_Object_Stage_Code as _osc
        import O4_UI_Utils as UI
        from auto_patch_v2.airport import object_stage_reuse as _osr
        from auto_patch_v2.airport import pack_journal as _pj
        from auto_patch_v2.pipeline import xplat as _xplat
        tile_name = FNAMES.short_latlon(tile.lat, tile.lon)
        return _osr.StageReuse(
            tile_name, mesh_path, code=_osc.runtime_digest(),
            env=_xplat.environment(),
            exclude_dirs=(_pj.path_for(tile.build_dir, tile_name),),
            cache_root=FNAMES.airport_mod_cache_root(), on=reuse_enabled(),
            say=lambda line: UI.vprint(1, line))
    except Exception:
        return None


def _reuse_folder(plan_) -> str:
    """Where an airport's object-stage record is kept: its pack's mod-cache
    folder, beside the partition and the v2 stage records."""
    import O4_File_Names as FNAMES
    from auto_patch_v2.airport import dsf as _dsf2
    return _dsf2.mod_cache_dir(FNAMES.airport_mod_cache_root(),
                               os.path.basename(os.path.normpath(plan_.pack_root)))


def _reuse_recipe(reuse, plan_, tile, patch_dir: str, *, writes: tuple,
                  omit: _t.Sequence, foreign: _t.Sequence = (),
                  neighbours: _t.Mapping | None = None) -> "dict | None":
    """One airport's reuse key (``object_stage_reuse.airport_recipe``), or
    ``None``: no reuse, or a key that could not be taken (it runs).  The
    sibling plans' outlines (§9a) key it too, and the ground of every
    neighbour tile its bodies may stand on (#2129, :func:`_neighbour_marks`)."""
    if reuse is None:
        return None
    try:
        from .optimise_stage import recorded_key
        return reuse.airport_recipe(plan_, tile.lat, tile.lon, patch_dir,
                                    writes=writes, omit=omit,
                                    engine=_engine_version(),
                                    optimise=recorded_key(plan_.pack_root,
                                                          tile.lat, tile.lon),
                                    foreign=_outlines_key(foreign),
                                    neighbours=neighbours)
    except Exception:
        return None


def _plan_key(plan_path: str) -> str:
    """A plan file's key, ``ICAO`` or ``ICAO~k`` (``o4_v2_rebake_<key>.json``):
    the name its placement plan JSON is written under."""
    return os.path.basename(plan_path)[len("o4_v2_rebake_"):-len(".json")]


def _plan_icao(plan_path: str) -> str:
    """The airport a plan file is of (``o4_v2_rebake_<ICAO>[~k].json``)."""
    base = os.path.basename(plan_path)[len("o4_v2_rebake_"):]
    return base.split("~", 1)[0].split(".", 1)[0]


def _iso_outlines(plan_) -> tuple:
    """§9a: ``isolated_seat.outlines`` of one plan; ``()`` for a plan whose
    parts cannot be read (it blocks nothing, as in ``_sibling_outlines``)."""
    from auto_patch_v2.airport.isolated_seat import outlines
    try:
        return outlines(plan_)
    except Exception:                           # noqa: BLE001
        return ()


def _sibling_outlines(plans: _t.Sequence[str], screens: _t.Mapping) -> dict:
    """``{icao: {plan path: outlines}}`` of every COMPANION plan already
    written beside the patch (``~k``); a plan that cannot be read blocks
    nothing (its own placement says why below)."""
    from auto_patch_v2.model import rebake as _rb
    out: dict = {}
    for p in plans:
        if "~" not in os.path.basename(p) or p in screens or not os.path.isfile(p):
            continue
        try:
            with open(p, encoding="utf-8") as fh:
                out.setdefault(_plan_icao(p), {})[p] = _iso_outlines(
                    _rb.RebakePlan.from_json(fh.read()))
        except Exception:                       # noqa: BLE001
            continue
    return out


def _outlines_key(outlines: _t.Sequence) -> str:
    """A digest of sibling outlines for the reuse key (``""``: none)."""
    if not outlines:
        return ""
    import hashlib
    return hashlib.sha256(repr(tuple(outlines)).encode()).hexdigest()[:16]


#: The one line a custom-patched airport's object stage says (owner
#: RULINGS 2026-11-18k), after its ICAO.
_CUSTOM_PATCH_LINE = ("custom patch in use — the airport's pack is used "
                     "unmodified (as the patch's author designed it)")


def _custom_patch_airports(patch_dir: str) -> dict:
    """``{ICAO: [files]}`` of the airports a CUSTOM patch covers in
    *patch_dir*: a manual patch that is not the patch editor's own
    ``<ICAO>_edited.patch.osm`` (owner RULINGS 2026-11-18k).  Such an
    airport's pack is used unmodified — the patch was likely designed for
    it; an edited patch keeps 2026-11-03e (13), its objects re-placed.
    Only an airport that uses its custom patch "As made" (#2179,
    ``O4_Custom_Patch_Use``): one on "Our auto patch" is auto-patched,
    its objects placed as for any other airport."""
    import O4_Custom_Patch_Use as CUSTOM_USE

    return CUSTOM_USE.as_made_files(patch_dir)


def _pack_stand_down(tile, icao: str | None = None) -> str:
    """Why no pack file may be written by this build (for *icao*, or for
    any airport of the tile), or ``""`` — the object stage's three
    switches, in one place for the unpatched-airport restore (the
    placement loop below words its own lines)."""
    import O4_Airport_Fit as AIRPORT_FIT

    from .config import DSF_OBJECT_REANCHOR
    if not (AIRPORT_FIT.fits(tile, icao) if icao
            else AIRPORT_FIT.any_fits(tile)):
        return '"Modify custom airports" is off'
    if os.environ.get("O4_PACK_WRITES") == "measure_only":
        return "this is a lane build (O4_PACK_WRITES=measure_only)"
    from . import pack_copy as _copy
    if _copy.copy_dir() is not None:     # #2041: the restore reads the install
        return "this is a pack-copy lane build (O4_PACK_WRITES=copy:)"
    if not DSF_OBJECT_REANCHOR:
        return "DSF_OBJECT_REANCHOR is off"
    return ""


def restore_unpatched_packs(tile, scenery_dir: str | None = None) -> dict:
    """AN AIRPORT LEFT WITHOUT A PATCH GETS ITS ORIGINAL PACK BACK (owner
    RULINGS 2026-10-12d), AND SO DOES ONE A CUSTOM PATCH COVERS (2026-11-18k,
    ``_custom_patch_airports``).  For every airport this tile is
    built without (``O4_Unpatched_Airports.read``) or with a custom patch,
    every pack DSF of this tile an
    earlier build re-seated for it is restored
    (``unpatched_pack.restore_airport``); a restore that cannot be done
    or proven is NAMED on that airport's record and in the log.

    The packs are found from the engine's own write records
    (``object_rebake.modified_packs``) — the airport's plan was set aside
    with its patch.  A disabled pack and a pack inside the base simulator
    are never touched; an airport no record names is a no-op.  Returns
    ``{"restored": n, "recomposed": n, "unproven": n}``.  Never raises."""
    import O4_File_Names as FNAMES
    import O4_Scenery_Packs as _SP
    import O4_UI_Utils as UI
    import O4_Unpatched_Airports as UNPATCHED
    from auto_patch_v2.airport import unpatched_pack as _up
    from tile_bundle import pack_dev as _dev

    from . import dsf_reader as _DSFR
    from . import object_rebake as _OR
    from . import pack_copy as _copy
    from .post_mesh import _is_protected_scenery_root, object_anchor_worklist_path

    counts = {_up.RESTORED: 0, _up.RECOMPOSED: 0, _up.UNPROVEN: 0}
    try:
        # RULINGS 2026-11-18k: a custom patch's airport gets its pack back
        # unmodified too — the patch was likely designed for it
        custom = set(_custom_patch_airports(
            os.path.dirname(object_anchor_worklist_path(tile))))
        import O4_Airport_Fit as AIRPORT_FIT
        for icao in sorted(custom):     # silent when the box is off (#42)
            UI.vprint(0 if AIRPORT_FIT.fits(tile, icao) else 2,
                      f"  [v2 rebake] {icao}: {_CUSTOM_PATCH_LINE}")
        unpatched = [rec["icao"] for rec in UNPATCHED.read(tile)] + sorted(custom)
        if not unpatched:
            return counts
        if scenery_dir is None:
            import O4_Config_Utils as CFG
            scenery_dir = getattr(CFG, "custom_scenery_dir", "") or ""
        tile_name = FNAMES.short_latlon(tile.lat, tile.lon)
        for pack in _OR.modified_packs(scenery_dir, tile_name):
            pack_root = pack["pack_path"]
            if _is_protected_scenery_root(pack_root) \
                    or not _SP.pack_enabled(pack_root) \
                    or _dev.objects_frozen(pack_root):    # RULINGS 11m (3)
                continue
            for record_path in _OR._v2_record_paths(pack_root):
                dsf_path = os.path.join(os.path.dirname(record_path),
                                        tile_name + ".dsf")
                for icao in sorted(set(unpatched)
                                   & set(_up.seated_airports(dsf_path))):
                    stand_down = _pack_stand_down(tile, icao)
                    if stand_down:
                        out = _up.Outcome(_up.UNPROVEN, dsf_path, reason=(
                            "it was not restored because " + stand_down))
                    else:
                        try:
                            out = _up.restore_airport(
                                pack_root, dsf_path, icao,
                                _DSFR._dsftool_path() or "DSFTool",
                                allow_live_install=_copy.write_guard(pack_root),
                                engine_version=_engine_version())
                        except Exception as exc:
                            out = _up.Outcome(_up.UNPROVEN, dsf_path,
                                              reason=str(exc))
                    counts[out.state] = counts.get(out.state, 0) + 1
                    if out.state == _up.UNPROVEN:
                        text = (
                            f"The scenery pack {pack['pack_name']} was changed "
                            f"by an earlier build for this airport's graded "
                            f"ground and could not be put back to its "
                            f"original: {out.reason} Its objects may float or "
                            f"sink there.")
                        UNPATCHED.note_pack(
                            tile, icao, text, pack=str(pack["pack_name"]),
                            reason=str(out.reason))
                        UI.loud_warning(f"   {icao}: {text}")
                    elif out.state != _up.NONE:
                        kept = (f"; {', '.join(out.kept)} keep their placements"
                                if out.kept else "")
                        why = ("custom patch in use" if icao in custom
                               else "left without a patch")
                        UI.vprint(0, f"  [v2 rebake] {icao}: {why} — "
                                     f"pack {pack['pack_name']} "
                                     f"{tile_name}.dsf is back to its original "
                                     f"for this airport ("
                                     f"{len(out.bodies_removed)} split "
                                     f"bod(ies) removed{kept})")
                    # #1884 round 2 B1: this tile's guest rows of the
                    # airport in the pack's other DSFs went with it
                    for n in out.neighbours:
                        where = os.path.basename(n.dsf_path)
                        if n.state == _up.UNPROVEN:
                            UI.loud_warning(
                                f"   {icao}: the objects of pack "
                                f"{pack['pack_name']} this tile wrote in "
                                f"{where} could not be taken out: {n.reason}")
                        elif n.state != _up.NONE:
                            UI.vprint(0, f"  [v2 rebake] {icao}: pack "
                                         f"{pack['pack_name']} {where} no "
                                         f"longer carries this tile's "
                                         f"objects of the airport")
    except Exception as exc:
        import O4_Airport_Fit as AIRPORT_FIT  # silent when the box is off (#42)
        UI.vprint(1 if AIRPORT_FIT.any_fits(tile) else _STAND_DOWN_VERBOSITY,
                  f"  [v2 rebake] unpatched-airport pack restore failed: {exc}")
        UI.vprint(2, traceback.format_exc())
    return counts
