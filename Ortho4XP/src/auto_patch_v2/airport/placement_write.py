"""THE WRITE HALF, JOINED (owner RULINGS 2026-09-11e (3); spec
``object-placement-spec.md`` §9).

Round one produced the two halves and no join: ``placement_plan`` decides
the bodies, their anchors and the cut files; ``dsf_write`` edits, encodes
and verifies the pack's DSF.  THIS module is the single order in which a
pack is changed, so that the engine's write half and every tool run the
same sequence and nobody grows a second one:

0. the RESTORE (owner RULINGS 2026-09-11f (1); spec §8's one-shot
   restore, run on every ``agl`` write): every ``<obj>.anchor_bak`` in
   the pack is copied back over its object BEFORE any file is written.
   The v1 seat baked its deltas into the pack's own ``.obj`` files and
   kept the originals beside them; under the placement law those deltas
   are wrong twice over — a body's vertices are re-anchored by the CUT,
   and a placement the plan keeps WHOLE is never rewritten at all, so it
   would otherwise render on the old seat's vertex offsets forever.  The
   pass is idempotent (a pack with no backup restores nothing, a pack
   already restored copies nothing) and the backups are KEPT: they are
   what ``placement_plan.pristine_path`` reads, and §8 deletes them with
   the seat, not before.  The PREVIOUS write's OWN body files go in the
   same step (11m) — the ones ``o4_placement_provenance.json`` names,
   and only those, each confirmed to carry this writer's ``CUT_MARK``;
1. the PLAN — ``conversions`` for every MSL / AGL row of the dump (11d:
   stock placements convert too), ``splits`` for the placements whose
   bodies were coarsened into more than one file, ``kept`` for the rest;
2. the CUT FILES into the pack's ``objects/`` under NEW names
   (``<stem>__b<k>.obj``): an authored file is never opened for writing,
   so no ``.anchor_bak`` is needed for them and a rerun overwrites only
   what this writer itself made;
3. the DSF — ``dsf_write.write_pack``: the pristine DSF is kept once as
   ``<name>.dsf.anchor_bak`` and is the source of every dump, the edited
   text is encoded, VERIFIED against the re-dump, and only then moved
   into place beside ``o4_placement_provenance.json``;
4. the DUMP CACHE — the read path (v1's DSF reader and its mtime-keyed
   ``<dsf>.<tag>.text``) is keyed on the DSF's mtime, which
   step 3 just changed; the caller passes its own
   ``refresh_dump(dsf_path)`` (v2 imports no v1 module) and it is called
   AFTER the move, so the next build reads the pack it wrote and not the
   07-30 dump (the OTHH precedent);
5. the PLAN JSON beside the patch — ``o4_v2_placement_<ICAO>.json``,
   which ``tools/seat_feet_census.py --placement-plan`` censuses.

NOTHING HERE DECIDES ANYTHING.  The bodies are ``placement_plan``'s, the
anchors ``anchor_rule``'s, the edit ``dsf_write``'s; what this adds is the
ORDER and the refusals — a split index that is also a conversion, a cut
file that would land on an authored name, a pack under a live X-Plane
install without the app's explicit ``allow_live_install``.
"""
from __future__ import annotations

import dataclasses as _dc
import json
import os
import typing as _t

from ..model.placement import (CUT_MARK, PLAN_FILENAME, PlacementPlan,
                               Provenance)
from . import authored_seat as _seat
from . import backup_state as _bs
from . import dsf as _dsf
from . import dsf_write as _dw
from . import obj8_memo as _obj8_memo
from . import facade_seat as _fs
from . import footprint_unit as _fu
from . import pack_journal as _pj
from . import pack_lock as _lock
from . import placement_plan as _pp
from . import split_guard as _sg
from . import tile_route as _route
from . import torn_pack as _tp
from .pit_frame import shifted as _pit_shifted

__all__ = ["PlacementWriteResult", "RestoreResult", "build_plan", "write_files",
           "restore_pack_objects", "apply_plan", "apply_routed"]

#: v1's seat kept the authored bytes beside the file it baked.
ANCHOR_BAK = ".anchor_bak"


@_dc.dataclass(frozen=True)
class RestoreResult:
    """Step 0 (11f (1)): the backups found and the objects put back."""

    backups: tuple[str, ...] = ()
    restored: tuple[str, ...] = ()
    #: the PREVIOUS write's body files, removed before this one (11m)
    bodies_removed: tuple[str, ...] = ()
    #: §12a rows O6 / O7 and D7: the stale backup was RETIRED under a
    #: ``.superseded-<UTC>`` name and the user's file was left alone
    adopted: tuple[str, ...] = ()
    #: §12a row O5: ours by WITNESS only — the live bytes were kept as
    #: ``<obj>.unrecognised-<UTC>`` before the backup went back over them
    unproven: tuple[str, ...] = ()

    @property
    def counts(self) -> dict[str, int]:
        return {"restore_backups": len(self.backups),
                "restore_restored": len(self.restored),
                "restore_bodies_removed": len(self.bodies_removed),
                "restore_adopted": len(self.adopted),
                "restore_unproven": len(self.unproven)}


@_dc.dataclass(frozen=True)
class PlacementWriteResult:
    """What the write did, in the shape the engine's summary prints."""

    plan: PlacementPlan
    plan_path: str
    files_written: tuple[str, ...]
    dsf: _dw.WriteResult | None
    dump_refreshed: str | None
    counts: _t.Mapping[str, int]
    restore: RestoreResult = RestoreResult()
    #: #1884 round 2 B2: the neighbour DSFs written with this tile's
    #: guest rows (apply_routed), one dsf_write.WriteResult each
    guests: tuple = ()


# ── step 1: the plan ────────────────────────────────────────────────────

@_obj8_memo.scoped
def build_plan(rebake_plan: _t.Any, dump: _t.Any, surface: _t.Callable,
               *, icao: str, pack_name: str, pack_root: str, dsf_path: str,
               split_tol_m: float, elevated_base_m: float = 0.0,
               line_segment_m: float = 0.0, line_stations_max: int = 0,
               line_ratio: float = 0.0, line_max_h: float = 0.0,
               line_ribbon: _t.Any = None,
               foot_band_m: float = 0.0,
               coarsen_reach_m: float = 0.0, contact_eps_m: float = 0.0,
               rigid_reach_m: float = 0.0,
               bind_ground_m: float = 0.0,
               roof_bind_m: float = 0.0,
               cluster_min_m2: float = 0.0,
               touch_m: float = 0.0, connector_span_m: float = 0.0,
               chain_min_height_m: float = 0.0,
               # RULINGS 2026-10-14p (3): ``[placement] piece_reach_m``
               piece_reach_m: float = 0.0,
               contents_min_fraction: float = 0.0,
               sheet_chain_min_fraction: float = 0.0,
               airside_floor: bool = False,
               # RETIRED (owner RULINGS 2026-09-17t): the low-side pad
               # datum is gone; kept as an accepted no-op keyword because
               # ``src/auto_patch/engine_v2.py`` still passes it.
               low_side: bool = False,
               hard_tol_m: float = 0.02,
               abutment_step_m: float = 0.0,
               abutment_walk_max_m: float = 0.0,
               pads: _t.Sequence = (), rims: _t.Sequence = (),
               engine_version: str = "", law_digest: str = "",
               write_cuts: bool = True,
               decks: _t.Sequence = (),                                 # §49
               deck_on_fraction: float = 0.5,
               deck_edge_m: float = 0.0,
               deck_under_m: float = 0.0,
               jetway_strips: _t.Sequence = (),
               jetway_strip_m: float | None = None,
               # 10-01k Q1 (#162): the SEAT TILT cap, 0 disarms the seat
               seat_tilt_max_deg: float = 0.0,
               # RULINGS 2026-10-14p (1): ``[placement] frame_tilt_max_deg``
               frame_tilt_max_deg: float = 0.0,
               # 14g (2)/(3): ``[placement] authored_keep_tol_m``, 0 disarms
               authored_keep_tol_m: float = 0.0,
               # owner RULINGS 2026-10-14d (1): the base slabs that drape
               # (``slab_drape.drape_for_graded``) and the writer's law
               drape: "_t.Mapping[str, frozenset[int]] | None" = None,
               drape_law: _t.Any = None,
               # #1645: the tile whose DSF this plan writes (``tile_rows``)
               tile: "tuple[int, int] | None" = None,
               # RULINGS 2026-11-10i (#1977): the graded surface's runway
               # ends and ``runway_ends.approach_reach_m`` / ``peer_parallel_deg``
               runway_ends: _t.Sequence = (),
               approach_reach_m: float = 0.0,
               approach_heading_deg: float = 0.0,
               # #2042: the built mesh over the pack's graded facades
               # (``facade_seat.candidates_box``); ``None`` reads ``surface``
               facade_surface: _t.Callable | None = None,
               # #2090: the built mesh over the pack's .agp ground points
               # (``agp_ground.ground_box``); ``None`` reads ``surface``
               agp_surface: _t.Callable | None = None,
               # #2272 round 3: the built mesh over the kept terrain shells
               # (``shell_seat.shells_box``); ``None`` reads ``surface``
               shell_surface: _t.Callable | None = None,
               # #2090 A6: the graded surface's published AGP groups
               # (``placement_read.agp_groups_from_graded_doc``); ``None``
               # re-derives them (a surface graded before the key)
               agp_groups: "_t.Sequence[_t.Mapping] | None" = None,
               # #1908: ``free_column.law_of([placement])``; ``None`` disarms
               free_column: _t.Any = None,
               # §9a (#2063 round 3): the isolated seat's ``[cockpit]
               # motion_step_m`` (0 disarms), ``[placement] group_span_max_m``
               # and the sibling plans' outlines (``isolated_seat.outlines``)
               motion_step_m: float = 0.0,
               isolated_span_max_m: float = 0.0,
               isolated_foreign: _t.Sequence = (),
               # §9a A1: ``[placement] isolated_base_min_fraction`` (0 disarms)
               isolated_base_min_fraction: float = 0.0,
               # §9a I9 (#2074): ``[placement] isolated_sheet_max_aspect``
               isolated_sheet_max_aspect: float = 0.0,
               # #1837: ``ground_frame_riders.law_of([placement])``; ``None`` disarms
               ground_rider_law: _t.Any = None,
               # #2110 R3: ``touch_seat.law_of([placement])``; ``None`` disarms
               touch_seat: _t.Any = None,
               # #2144 P2: ``deck_profile.law_of(structures)``; ``None`` disarms
               deck_warp: _t.Any = None,
               # RULINGS 2026-11-18c: ``floor_deck_ends.law_of(structures)``;
               # ``None`` disarms
               floor_deck_ends: _t.Any = None,
               # RULINGS 2026-11-19j: ``split_bar.law_of([placement])``;
               # ``None`` disarms
               split_bar: _t.Any = None,
               # #2293: ``[placement] sink_buried_m`` (0 disarms)
               sink_buried_m: float = 0.0,
               # #2293: the built mesh over the sunk rows (``buried_sink.
               # sinks_box``); ``None`` reads ``surface``
               sink_surface: _t.Callable | None = None,
               ) -> tuple[PlacementPlan, tuple, _pp.SplitSet]:
    """``(plan, cut files, the SplitSet behind it)``.

    ``rebake_plan`` is the build's own ``<ICAO>.rebake.json`` model (the
    pack read once, its parts and the ε-contact graph — the bodies ARE
    its); ``dump`` a ``airport/dsf.DsfDump`` of the pack's DSF;
    ``surface`` the design surface X-Plane will drape on
    (``surface(lat, lon) -> z | None``).

    A placement that is SPLIT is never also converted: its rows are
    replaced outright (``dsf_write.edit_dump`` refuses the overlap), so
    the conversions are filtered by the split indices here, where the two
    lists are first seen together.

    ONE AIRPORT, SEVERAL TILE DSFS (#1645): ``tile`` names the DSF written
    here, and the plan and riders are first narrowed to its rows
    (``tile_rows.for_tile``)."""
    from .pack_forests import converted_objects, without_converted
    from .tile_rows import for_tile
    rebake_plan, jetway_strips = for_tile(rebake_plan, jetway_strips, tile)
    # #1710: the tree objects the recorded 3D upgrade turns into forests
    # leave the DSF, bodies and all — never seated, never cut
    rebake_plan = without_converted(rebake_plan, converted_objects(dsf_path))
    ss = _pp.build_splits(rebake_plan, surface, pads, rims, write=write_cuts,
                          split_tol_m=split_tol_m, elevated_base_m=elevated_base_m,
                          line_segment_m=line_segment_m,
                          line_stations_max=line_stations_max,
                          line_ratio=line_ratio, line_max_h=line_max_h,
                          line_ribbon=line_ribbon,
                          foot_band_m=foot_band_m,
                          coarsen_reach_m=coarsen_reach_m,
                          contact_eps_m=contact_eps_m,
                          rigid_reach_m=rigid_reach_m,
                          bind_ground_m=bind_ground_m,
                          roof_bind_m=roof_bind_m,
                          cluster_min_m2=cluster_min_m2,
                          touch_m=touch_m,
                          connector_span_m=connector_span_m,
                          chain_min_height_m=chain_min_height_m,
                          piece_reach_m=piece_reach_m,
                          contents_min_fraction=contents_min_fraction,
                          sheet_chain_min_fraction=sheet_chain_min_fraction,
                          airside_floor=airside_floor,
                          abutment_step_m=abutment_step_m,
                          abutment_walk_max_m=abutment_walk_max_m,
                          decks=decks, deck_on_fraction=deck_on_fraction,
                          deck_edge_m=deck_edge_m, deck_under_m=deck_under_m,
                          seat_tilt_max_deg=seat_tilt_max_deg,
                          frame_tilt_max_deg=frame_tilt_max_deg,
                          rows=getattr(dump, "placements", None),
                          authored_keep_tol_m=authored_keep_tol_m,
                          drape=drape, drape_law=drape_law,
                          tile_box=_sg.box_of_tile(tile, dsf_path),
                          routable=_route.routable(pack_root, tile),
                          exclusions=_exclusions(rebake_plan, tile, dsf_path),
                          free_column=free_column,
                          motion_step_m=motion_step_m,
                          isolated_span_max_m=isolated_span_max_m,
                          isolated_foreign=isolated_foreign,
                          isolated_base_min_fraction=isolated_base_min_fraction,
                          isolated_sheet_max_aspect=isolated_sheet_max_aspect,
                          touch_seat=touch_seat, deck_warp=deck_warp,
                          split_bar=split_bar)
    # RULINGS 2026-11-30c (#2243): a sunk approach gantry is seated whole, by
    # its top beam plane, before anything reads where its frame stands
    from .adapted_riders import authored_zeros
    from .gantry_seat import gantry_seats, without_rows
    _auth = getattr(rebake_plan, "authored_seats", ()) or ()
    gantry = gantry_seats(
        dump, surface, pack_root, runway_ends, reach_m=approach_reach_m,
        heading_tol_deg=approach_heading_deg, contact_m=elevated_base_m,
        law=ground_rider_law, skip=_seat.kept_rows(_auth),
        authored=authored_zeros(_auth))
    ss = without_rows(ss, frozenset(m.index for m in gantry))
    splits, kept = _pp.to_placement_records(ss)
    conversions, msl, riders, counts_extra = dump_rows(
        dump, rebake_plan, ss, splits, surface, pack_root, tol_m=hard_tol_m,
        pads=pads, jetway_strips=jetway_strips, gate_m=jetway_strip_m,
        keep_tol_m=authored_keep_tol_m, feet_tol_m=split_tol_m,
        elevated_m=elevated_base_m, runway_ends=runway_ends,
        approach_reach_m=approach_reach_m,
        approach_heading_deg=approach_heading_deg,
        ground_rider_law=ground_rider_law, floor_deck_ends=floor_deck_ends,
        shell_surface=shell_surface, sink_buried_m=sink_buried_m,
        sink_surface=sink_surface, gantry=gantry)
    # #2042: a graded facade's plane comes down onto its drawn ground
    fseats, ffiles, fcounts = _fs.plan_seats(
        dump, pack_root, surface if facade_surface is None else facade_surface)
    # #2090: .agp rows joined by an authored connector seat as one group
    from . import agp_ground as _ag
    aseats, afiles, acounts = _ag.plan_lifts(
        dump, pack_root, surface if agp_surface is None else agp_surface,
        published=agp_groups,
        riders=frozenset(r.index for r in riders if getattr(r, "strip_id", "")))
    files = tuple(f for s in ss.splits for f in s.files) + ffiles + afiles
    counts = dict(ss.counts)
    counts.update(counts_extra)
    counts.update(fcounts)
    if aseats:
        counts.update(acounts)
    plan = PlacementPlan(
        icao=icao, pack_name=pack_name, pack_root=pack_root, dsf_path=dsf_path,
        dsf_backup_path=dsf_path + ".anchor_bak",
        provenance=Provenance("", engine_version, law_digest, counts),
        conversions=conversions, splits=splits, kept=kept, msl_seats=msl,
        riders=tuple(riders),
        jetway_strips=tuple(dict(j) for j in (jetway_strips or ())),
        facade_seats=fseats, agp_seats=aseats)
    return plan, files, ss


def _exclusions(rebake_plan: _t.Any, tile: "tuple[int, int] | None",
                dsf_path: str) -> list:
    """#2075: the ``sim/exclude_obj`` boxes of every pack X-Plane draws
    above the plan's AUTHORED pack on this DSF's tile
    (``exclusion.boxes_above``; a pack copy is read as the pack it
    copies).  ``[]`` when the tile or the pack cannot be named."""
    from .exclusion import boxes_above
    box = _sg.box_of_tile(tile, dsf_path)
    root = str(getattr(rebake_plan, "pack_root", "") or "")
    if box is None or not root:
        return []
    return boxes_above(root, int(box[1]), int(box[0]))


def _deck_ends_seated(dump: _t.Any, records: tuple, surface: _t.Callable,
                      pack_root: str, law: _t.Any) -> tuple[tuple, tuple]:
    """``(records, lifts)``: the object-floor frame decks RULINGS 2026-11-18c
    seats by their own end lines (``floor_deck_ends``), each logged."""
    if law is None:
        return records, ()
    from . import floor_deck_ends as _fde
    lifts = _fde.end_lifts(dump, records, surface, pack_root, law)
    for d in lifts:
        print("  " + _fde.log_line(d))
    return _fde.lifted(records, lifts), lifts


def _shells_seated(records: tuple, surface: _t.Callable) -> tuple:
    """The records with every kept terrain shell's set moved by its skirt
    seat on ``surface`` (``shell_seat``), each logged."""
    from . import shell_seat as _ss
    records, reps = _ss.seat_shells(records, surface)
    for rep in reps:
        print("  " + _ss.log_line(rep))
    return records


def dump_rows(dump: _t.Any, rebake_plan: _t.Any, ss: _t.Any, splits: _t.Sequence,
              surface: _t.Callable, pack_root: str, *, tol_m: float,
              pads: _t.Sequence = (), jetway_strips: _t.Sequence = (),
              gate_m: float | None = None,
              keep_tol_m: float = 0.0,
              feet_tol_m: float = 0.3,
              elevated_m: float = 0.0,
              runway_ends: _t.Sequence = (),
              approach_reach_m: float = 0.0,
              approach_heading_deg: float = 0.0,
              ground_rider_law: _t.Any = None,
              floor_deck_ends: _t.Any = None,
              shell_surface: _t.Callable | None = None,
              sink_buried_m: float = 0.0,
              sink_surface: _t.Callable | None = None,
              gantry: _t.Sequence = ()) -> tuple[tuple, tuple, tuple, dict]:
    """THE ROW HALF of the plan — ``(conversions, msl seats, riders,
    counts)``: what becomes of every DSF row the SPLIT did not replace.
    ONE implementation, two callers (:func:`build_plan` and
    ``tools/obj8_split_report.py``).

    A row is SETTLED, and none of the three below touches it, when its
    placement is split (its rows are replaced outright — ``dsf_write.
    edit_dump`` refuses the overlap) or when its AUTHORED SEAT IS KEPT
    (spec §18 (3) (b); owner RULINGS 2026-10-07b (1): "the expectation is
    that they all are at the correct elevation without any changes") —
    that row's elevation column IS the author's seat and stays as written.

    * every other ``OBJECT_MSL`` row converts to on-ground
      (``dsf_write.conversions_for_dump``); an ``OBJECT_AGL`` row is kept
      as authored (owner RULINGS 2026-10-14g (1)) unless §18 RE-SEATED it;
    * §16g (5) PER-PLACEMENT ELEVATION (owner RULINGS 2026-09-13bw): a
      MULTI-ANCHOR resource — one file at N anchors needing N seats — is
      dropped from the plan and seated HERE, on the row, the one place the
      dump and the plan are seen together; a row so seated keeps an
      elevation column and is not also converted;
    * the riders (:func:`seat_riders`);
    * 14g (2): an ``OBJECT_AGL`` row whose written ``OBJECT_MSL`` would
      equal its drape within ``keep_tol_m`` stays AGL
      (:func:`_agl_rows_kept`; 0 disarms);
    * owner answer 48 (#1102): a converted ``OBJECT_MSL`` row is seated
      on its row with its geometry's feet on the surface under them
      (``msl_feet.feet_seats``) instead of converted;
    * owner RULINGS 2026-11-10i (#1977): an origin-built converted set on
      a runway's extended centreline is seated with its origin at the
      runway end (``centreline_seat.centreline_seats``; no ``runway_ends``
      or a 0 reach disarms);
    * RULINGS 2026-11-30c (#2243): the sunk approach gantries ``gantry``
      (``gantry_seat.gantry_seats``) are settled by those seats;
    * #2293: an unsettled ``OBJECT_AGL`` SINK that buries its building on
      every side, with the hill it was sunk for beside it, converts like a
      §18 re-seated row (``buried_sink.buried_rows``; ``sink_buried_m`` 0
      disarms)."""
    _records = getattr(rebake_plan, "authored_seats", ()) or ()
    # #1949: a walled pit's frame raised to the airside rail group meeting it
    _records = _pit_shifted(_records, getattr(ss, "pit_shifts", None) or {})
    # RULINGS 2026-11-18c: a floor frame's deck between two higher roads
    # is seated by its own end lines
    _records, _deck_lifts = _deck_ends_seated(dump, _records, surface, pack_root,
                                              floor_deck_ends)
    # #2272 round 3: a kept terrain shell is seated by its skirt on the mesh
    _records = _shells_seated(_records, surface if shell_surface is None else shell_surface)
    conversions, _kept = _dw.conversions_for_dump(
        dump, pack_root, convert_agl=_seat.reseated_rows(_records))
    kept_idx = _seat.kept_rows(_records)
    # owner RULINGS 2026-10-20aq (#1169): a terrain feature's origin set
    # keeps its authored row — never converted, never re-seated
    from . import terrain_feature as _tf
    features = _tf.feature_rows(dump, pack_root)
    # #1201: a placement the stage KEPT because its authored seat lands
    # (owner RULINGS 2026-10-14g (3)) keeps its authored row — converting
    # its OBJECT_MSL row to on-ground is not "kept as authored"
    landed = landed_keeps(ss)
    # issue #1730: a terrain-shaped hard deck's row is seated at its DEM fit
    from . import terrain_shaped as _ts
    _split_ix = frozenset(s.placement.index for s in splits)
    terrain = _ts.row_seats(dump, _records, _split_ix)
    # an adapted lifted row moves only where that changes something (14g (2))
    _adapted = tuple(m for m in terrain if m.why == _ts.ADAPTED_WHY)
    terrain = (tuple(m for m in terrain if m.why != _ts.ADAPTED_WHY)
               + _agl_rows_kept(dump, _adapted, surface, keep_tol_m)[0])
    _terrain_ix = frozenset(m.index for m in terrain)
    settled = (_split_ix | kept_idx | features | landed | _terrain_ix
               | frozenset(m.index for m in gantry))
    _rows = list(getattr(dump, "placements", ()) or ())
    authored_rows = sum(1 for i in kept_idx | landed if 0 <= i < len(_rows)
                        and _rows[i].kind in _dw.CONVERTIBLE_KINDS)
    conversions = tuple(c for c in conversions if c.index not in settled)
    flat = getattr(rebake_plan, "flat", None)
    ground = None if flat is None else flat.z0_m
    msl_counts: dict[str, int] = {}
    # #2293: a sink that buries its building on every side converts
    from .buried_sink import buried_rows
    _buried = buried_rows(dump, pack_root, surface if sink_surface is None else sink_surface,
                          bar_m=sink_buried_m,
                          skip=settled | frozenset(c.index for c in conversions),
                          counts=msl_counts)
    if _buried:
        conversions = conversions + tuple(
            c for c in _dw.conversions_for_dump(dump, pack_root, convert_agl=_buried)[0]
            if c.index in _buried)
    from .hung_rows import hung_rows as _hung
    msl = _fu.msl_seats_for_dump(dump, rebake_plan, ss.unit_seats, surface,
                                 pack_root, settled, tol_m=tol_m,
                                 authored_ground=ground, counts=msl_counts,
                                 hung=_hung(_rows, pack_root, elevated_m))  # #1726
    conv0 = conversions
    seated = frozenset(m.index for m in msl)
    conversions = tuple(c for c in conversions if c.index not in seated)
    riders, msl, conversions = seat_riders(
        dump, jetway_strips, pads, surface, settled, msl, conv0, conversions,
        tol_m=tol_m, authored_ground=ground, gate_m=gate_m)
    msl, agl_kept = _agl_rows_kept(dump, msl, surface, keep_tol_m)
    # owner answer 48 (2026-10-20, #1102): a converted OBJECT_MSL row is
    # seated by its geometry's FEET, on its row, not by its origin
    from . import msl_feet as _mf
    # RULINGS 2026-11-10i (#1977): an approach-light set off a runway end
    from .centreline_seat import centreline_seats
    ends_seated, conversions = centreline_seats(
        dump, conversions, surface, pack_root, runway_ends,
        reach_m=approach_reach_m, heading_tol_deg=approach_heading_deg,
        tol_m=feet_tol_m, counts=msl_counts)
    # (``feet_tol_m`` = ``[placement] split_tol_m``, the seat's materiality)
    feet, conversions = _mf.feet_seats(dump, conversions, surface, pack_root,
                                       ss.unit_seats, tol_m=feet_tol_m,
                                       drape_tol_m=tol_m, counts=msl_counts)
    msl = tuple(msl) + ends_seated + feet + terrain + tuple(gantry)
    # owner RULINGS 2026-10-22f (#1214): a lifted row inside a re-seated
    # frame moves with the frame (KMCI's 614 terminal seats)
    from .frame_riders import frame_rider_seats
    from .adapted_riders import authored_zeros, family_seats
    _auth = authored_zeros(_records)
    _taken = (settled | frozenset(m.index for m in msl)
              | frozenset(c.index for c in conversions))
    # the rest of an adapted row's anchor family stands at its zero too
    msl = msl + family_seats(dump, _auth, _taken, surface, keep_tol_m)
    _taken = _taken | frozenset(m.index for m in msl)
    msl = msl + frame_rider_seats(dump, splits, surface, _taken, msl_counts, _auth)
    # #1252: a stock row the plan never sees, standing on a re-seated
    # OBJECT_MSL frame's deck, moves with that frame instead of converting
    msl, conversions = deck_riders_of_pack(dump, pack_root, splits, msl,
                                           conversions, surface, elevated_m,
                                           msl_counts, _auth, ground_rider_law, gantry,
                                           getattr(rebake_plan, "pack_root", ""))
    # #1639: a lifted row whose lift now buries its feet stands on them
    msl = msl + _mf.lifted_feet_seats(
        dump, (_taken | frozenset(m.index for m in msl)
               | frozenset(r.index for r in riders)
               | frozenset(k.index for k in (getattr(ss, "kept", ()) or ()))),
        surface, pack_root,
        ss.unit_seats, tol_m=feet_tol_m, counts=msl_counts)
    # #2356 row 21: no row drapes on a walled cut's rise
    from .cut_rise import rise_rows
    on_rise = rise_rows(dump, getattr(surface, "rises", None), surface,
                        _split_ix | frozenset(m.index for m in msl)
                        | frozenset(r.index for r in riders))
    if on_rise:
        msl = msl + on_rise
        conversions = tuple(c for c in conversions
                            if c.index not in {m.index for m in on_rise})
        msl_counts["rows_off_rise"] = len(on_rise)
    from . import riders as _riders
    counts: dict[str, int] = {"conversions": len(conversions),
                              "authored_rows_kept": authored_rows,
                              "msl_seats": len(msl),
                              "agl_rows_kept_unchanged": agl_kept,
                              "terrain_feature_rows_kept": len(features),
                              "terrain_shaped_rows_seated": len(terrain)}
    if gantry:
        counts["centreline_gantry_rows_seated"] = len(gantry)
    if _deck_lifts:
        counts["floor_decks_seated_by_end_lines"] = len(_deck_lifts)
    counts.update(msl_counts)
    counts.update(_riders.rider_census(riders))
    counts.update(_fu.multi_anchor_census(dump, rebake_plan, msl, settled,
                                          ss.unit_seats))
    return conversions, msl, tuple(riders), counts


def deck_riders_of_pack(dump: _t.Any, pack_root: str, splits: _t.Sequence,
                        msl: tuple, conversions: tuple, surface: _t.Callable,
                        contact_m: float, counts: dict,
                        authored: _t.Sequence[tuple] = (),
                        ground_law: _t.Any = None, gantry: _t.Sequence = (),
                        installed_root: str = "") -> tuple[tuple, tuple]:
    """``(msl, conversions)`` with the pack's own STOCK ``OBJECT_MSL`` rows
    (a resource that does not resolve inside the pack: the plan never sees
    it) that stand on a re-seated frame's deck moved with that frame
    instead of converted to on-ground: an ``OBJECT_MSL`` frame's
    (``frame_riders.rider_seats``, #1252), else an ``OBJECT`` /
    ``OBJECT_AGL`` frame's at the zero its riders put it
    (``ground_frame_riders``, #1837; ``authored`` =
    ``adapted_riders.authored_zeros``; ``ground_law`` its
    ``ground_frame_riders.Law``, ``None`` disarms it; the rows of a seated
    ``gantry`` stand on its posts, their legs read from the library of the
    ``installed_root`` pack's install, ``gantry_posts``).  ``contact_m`` 0
    disarms both."""
    from ..model.placement import KIND_MSL
    from . import frame_riders as _dr
    from .gantry_posts import reads_leg
    from .ground_frame_riders import ground_rider_seats
    stock = [c.index for c in conversions if c.kind_before == KIND_MSL
             and not os.path.isfile(os.path.join(pack_root or "", c.resource))]
    if contact_m <= 0.0 or not stock:
        return msl, conversions
    frames = _dr.frame_moves(dump, pack_root, splits, msl, conversions, surface)
    rows = list(getattr(dump, "placements", ()) or ())
    riders = _dr.rider_seats(rows, stock, frames, contact_m, counts)
    done = frozenset(r.index for r in riders)
    if ground_law is not None:
        riders += ground_rider_seats(
            rows, [i for i in stock if i not in done], pack_root,
            _dr._written_zeros(rows, splits, msl, conversions, surface), surface,
            contact_m, ground_law, authored, counts,
            frozenset(g.index for g in gantry),
            reads_leg(pack_root, installed_root or pack_root, contact_m) if gantry else None)
    moved = frozenset(r.index for r in riders)
    return (tuple(msl) + riders,
            tuple(c for c in conversions if c.index not in moved))


def landed_keeps(ss: _t.Any) -> frozenset[int]:
    """The DSF row indices the placement stage kept whole because every
    body would land on its authored seat (``placement_file._cut_and_file``,
    owner RULINGS 2026-10-14g (3), reason ``authored_seat_lands``), or
    because it rides a carrier kept so (#2377, ``kept_rider``)."""
    from .kept_rider import REASON
    return frozenset(k.index for k in (getattr(ss, "kept", ()) or ())
                     if getattr(k, "reason", "") in ("authored_seat_lands", REASON))


def _agl_rows_kept(dump: _t.Any, msl: tuple, surface: _t.Callable,
                   tol_m: float) -> tuple[tuple, int]:
    """14g (2): ``(msl seats, AGL rows withdrawn)`` — an ``OBJECT_AGL``
    row is not re-expressed as ``OBJECT_MSL`` when that changes nothing
    (``authored_landing.msl_changes_nothing``): it stays AGL and keeps
    following the mesh.  One filter over every row seat (§16g (5) and the
    riders alike)."""
    from . import authored_landing as _al
    rows = list(getattr(dump, "placements", ()) or ())
    keep = tuple(m for m in msl
                 if not (0 <= m.index < len(rows) and _al.msl_changes_nothing(
                     rows[m.index], m.elevation, surface, tol_m)))
    return keep, len(msl) - len(keep)


def seat_riders(dump: _t.Any, jetway_strips: _t.Sequence, pads: _t.Sequence,
                surface: _t.Callable, split_idx: _t.AbstractSet[int],
                msl: tuple, conversions_all: tuple, conversions: tuple, *,
                tol_m: float, authored_ground: float | None,
                gate_m: float | None) -> tuple[tuple, tuple, tuple]:
    """jetway-strip spec §4 / C17 (issue #31): THE RIDERS — ``(riders,
    msl, conversions)``.  A placement the plan holds no geometry for rides
    the unit whose outline it stands at.  The population is the DESIGN
    side's (the graded surface's ``jetway_strips``), never a second host
    search.  A rider row is left ON GROUND where the terrain at its anchor
    already equals its unit's datum (after the strip law, the normal
    case); it carries ``OBJECT_MSL`` = datum + authored offset only on a
    CLAMPED gate, and never for an ``.agp`` (§4 (3), Q6 default).  Where
    §16g (5) had already written a row for a rider on ground it is
    withdrawn: the strip IS its seat.

    ONE implementation, two callers: :func:`build_plan` (the engine) and
    ``tools/obj8_split_report.py --write-pack`` (the lane's pack copy),
    which had carried no riders at all (lane ``ridercensus``)."""
    from . import riders as _riders
    riders = _riders.riders_for_dump(
        dump, jetway_strips, pads, surface, split_idx, tol_m=tol_m,
        authored_ground=authored_ground,
        # a CLAMPED GATE is a clamp within the gate's own strip depth
        # (spec §4 (1); lane ridercensus, #31)
        gate_m=gate_m)
    if riders:
        _ground = {r.index for r in riders if r.seat_why == "on_ground"}
        _have = {m.index for m in msl}
        from ..model.placement import MslSeat as _MslSeat
        msl = tuple(m for m in msl if m.index not in _ground) + tuple(
            _MslSeat(r.index, r.resource, r.lon, r.lat, r.heading_deg,
                     float(r.seat_z), "rider")
            for r in riders if r.seat_why == "msl_written"
            and r.index not in _have and r.seat_z is not None)
        _mi = frozenset(m.index for m in msl)
        conversions = tuple(c for c in conversions_all if c.index not in _mi)
    return tuple(riders), msl, conversions


# ── step 2: the cut files ───────────────────────────────────────────────

#: ``CUT_MARK`` (every file this writer makes carries it — ``obj8_split``'s
#: provenance line; it is what says a file on a split's name is OURS to
#: replace) is the model's, re-exported here: ``dsf_write`` reads the same
#: definition and cannot import this module.


def write_files(pack_root: str, files: _t.Sequence, *,
                allow_live_install: bool = False) -> tuple[str, ...]:
    """Write the cut OBJ8s into the pack under their new names.

    REFUSES to overwrite anything that is not itself a cut file of this
    writer (an authored object must never be replaced by a body of
    itself), and refuses a live X-Plane install without the app's own
    ``allow_live_install`` (§3.5: a lane writes a COPY)."""
    if not files:
        return ()
    if _dw.live_install_roots(pack_root) and not allow_live_install:
        raise PermissionError(
            f"REFUSING to write a live X-Plane installation: {pack_root!r} "
            f"(spec §3.5 — a lane writes a COPY of the pack)")
    out: list[str] = []
    for f in files:
        rel = f.resource.replace("\\", "/")
        path = os.path.join(pack_root, *rel.split("/"))
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                head = fh.read(4096)
            if CUT_MARK not in head:
                raise ValueError(
                    f"REFUSING to overwrite an authored object with a cut body: "
                    f"{rel!r} (the split names are new names only, §4.5)")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # latin-1 is deliberate (X-Plane reads OBJ8 text as 8-bit); the
        # newline is pinned so Windows does not rewrite the same object
        # with CRLF (lane xplatcrlf, 2026-09-17).
        with open(path, "w", encoding="latin-1", errors="replace",
                  newline="\n") as fh:
            fh.write(f.text)
        out.append(path)
    return tuple(out)


# ── step 0: the restore ─────────────────────────────────────────────────

def restore_pack_objects(pack_root: str, *, allow_live_install: bool = False,
                         dsf_path: str = "", icao: str = "") -> RestoreResult:
    """Put every ``<obj>.anchor_bak`` back over its object (11f (1)).

    ``icao`` (#25): the airport about to be written.  The previous
    write's bodies removed in this step are THAT airport's only — a
    sibling airport served by the same DSF keeps its bodies, which the
    DSF the caller is about to compose still references.  Without it,
    every airport's bodies (the whole-pack restore).

    A BYTE copy of the pristine file, only where the live file differs
    from it (so a second run writes nothing and no mtime moves), and only
    for ``.obj`` — the DSF's own ``<name>.dsf.anchor_bak`` is §3's
    backup, whose discipline ``dsf_write`` owns and which is the SOURCE
    of the dump, never a thing to copy back under it.  The backups
    themselves are kept.

    §12a — THE OBJECT TABLE (rows O1-O7), through
    ``backup_state.classify_object``.  Before it, EVERY backup whose live
    file differed was copied back: a ``.obj`` the user's NEW version of
    the pack had changed was reverted, and one the new version had
    DROPPED was RESURRECTED (``have = b""``).  Now:

    * O2 / O3 — the same bytes: nothing, or one ``utime`` so the next
      build is two stats and reads no file at all;
    * O4 / O5 — ours: the backup goes back, and under the WITNESS-only
      row O5 the live bytes are kept as ``<obj>.unrecognised-<UTC>``
      FIRST, because a witness is not a proof;
    * O6 / O7 — the USER'S file, or a file the new version dropped: the
      stale backup is RETIRED to ``.superseded-<UTC>`` and nothing is
      written over the pack.  The DSF's own ``.dsf.anchor_bak`` is
      retired here too when its live DSF is gone (row D7).

    Refuses a live X-Plane install without the app's explicit
    ``allow_live_install``, exactly as :func:`write_files` does: this
    writes pack files."""
    if _dw.live_install_roots(pack_root) and not allow_live_install:
        raise PermissionError(
            f"REFUSING to restore inside a live X-Plane installation: "
            f"{pack_root!r} (spec §3.5 — a lane writes a COPY of the pack)")
    backups: list[str] = []
    restored: list[str] = []
    adopted: list[str] = []
    unproven: list[str] = []
    for root, _dirs, names in os.walk(pack_root):
        for n in names:
            if not n.endswith(ANCHOR_BAK):
                continue
            live = os.path.join(root, n[: -len(ANCHOR_BAK)])
            bak = os.path.join(root, n)
            if live.lower().endswith(".dsf"):
                # row D7: the new version dropped this tile — retire the
                # backup so no later build dumps it; the DSF's own
                # discipline is ``dsf_write``'s in every other row.
                v = _bs.classify_dsf(live)
                if v.state is _bs.State.LIVE_MISSING:
                    try:
                        adopted.append(_bs.adopt(v))
                    except OSError:
                        pass
                continue
            if not live.lower().endswith(".obj"):
                continue
            backups.append(bak)
            v = _bs.classify_object(live, pack_root)
            if v.state in (_bs.State.REPLACED, _bs.State.LIVE_MISSING):
                # O6 / O7: the pack's own file, or one the new version
                # dropped.  NEVER overwrite, NEVER resurrect.
                try:
                    adopted.append(_bs.adopt(v))
                except OSError:
                    pass
                continue
            if not v.may_write:
                continue                       # O1 / O2: nothing to do
            try:
                if v.witness == "sha256" and v.state is _bs.State.PRISTINE:
                    # O3: the same bytes under a moved mtime — sync it and
                    # the pair is row O2 (two stats, no read) for ever
                    st = os.stat(bak)
                    os.utime(live, ns=(st.st_atime_ns, st.st_mtime_ns))
                    _bs.invalidate_memo()
                    continue
                if v.witness == "y-only":
                    # O5: a witness is not a proof — the bytes survive
                    unproven.append(_bs.preserve_live_copy(v))
                with open(bak, "rb") as fh:
                    want = fh.read()
                with open(live + ".tmp", "wb") as fh:
                    fh.write(want)
                os.replace(live + ".tmp", live)
                st = os.stat(bak)
                os.utime(live, ns=(st.st_atime_ns, st.st_mtime_ns))
                _bs.invalidate_memo()
            except OSError:
                continue
            restored.append(live)
    # 11m: the PREVIOUS write's own body files go too — and ONLY those.
    # ``o4_placement_provenance.json`` beside the DSF names them; a
    # pack with no provenance removes nothing.  Each is confirmed to
    # carry this writer's CUT_MARK before it is unlinked, so a corrupt
    # or hand-edited provenance can never delete an authored object.
    removed: tuple[str, ...] = ()
    if dsf_path:
        removed = _dw.remove_cut_files(
            _dw.written_body_files(pack_root, dsf_path, icao))
    return RestoreResult(tuple(sorted(backups)), tuple(sorted(restored)),
                         removed,
                         tuple(sorted(p for p in adopted if p)),
                         tuple(sorted(p for p in unproven if p)))


# ── steps 0-5: the whole write ──────────────────────────────────────────

def apply_plan(plan: PlacementPlan, files: _t.Sequence, tool: str,
               **kw: _t.Any) -> PlacementWriteResult:
    """ONE pack DSF's write: :func:`apply_routed` with no tile, so nothing
    is routed (a sibling pack, a tool writing a pack copy)."""
    return apply_routed(plan, files, tool, here=None, **kw)


@_dc.dataclass(frozen=True)
class _Write:
    """One DSF's part of :func:`apply_routed`: its plan, its body files,
    its omission and hand-set seats."""

    plan: PlacementPlan
    files: tuple
    omit: tuple = ()
    seats: _t.Mapping | None = None

    def minted(self) -> list[str]:
        return [os.path.join(self.plan.pack_root,
                             *f.resource.replace("\\", "/").split("/"))
                for f in self.files]


def apply_routed(plan: PlacementPlan, files: _t.Sequence, tool: str, *,
                 here: "_route.Tile | None" = None,
                 say: _t.Callable[[str], None] = lambda _s: None,
                 patch_dir: str = "", allow_live_install: bool = False,
                 work_dir: str | None = None,
                 refresh_dump: _t.Callable[[str], str | None] | None = None,
                 engine_version: str = "", law_digest: str = "",
                 omit: _t.Sequence = (), plan_key: str = "",
                 seats: _t.Mapping | None = None,
                 gen_recipe: _t.Mapping | None = None,
                 guest_ground: "_t.Callable[[_route.Tile], str] | None" = None
                 ) -> PlacementWriteResult:
    """THE PLACEMENT WRITE, in the one lawful order (module doc, steps
    0-5), over this tile's DSF and every neighbour DSF of the pack that
    takes guest rows (#1884 round 2 B2: ``tile_route``).
    ``plan_key`` names the plan JSON (``o4_v2_placement_<key>.json``;
    default the ICAO — a companion pack's plan is ``ICAO~k``).
    ``seats``: the hand-set object seats (#1703, ``write_pack(seats=)``).
    ``gen_recipe``: the generated decks / road bridges of this tile's DSF
    (spec 2123, ``write_pack(gen_recipe=)``).
    ``guest_ground(tile)``: the ground mark the guest bodies standing on
    ``tile`` were seated on (#2129, ``tile_route.neighbour_ground``), kept
    in their record row.

    Under the pack's write lock (``pack_lock``, B3), and ALL OR NOTHING:

    1. every DSF is classified BEFORE anything is written.  When this
       tile's write stands down (§12a (3) row 5, rows D2 / D8) nothing at
       all happens and ``BackupUnproven`` reaches the caller; a neighbour
       DSF that stands down takes no guest — its bodies stay in this
       tile's plan for ``split_guard``'s undo (written whole), and
       ``say`` names it;
    2. ONE ``pack_journal`` transaction over every DSF and body: the
       previous bodies of every write go, every new body lands, then each
       DSF is encoded — so a body that moved between this tile and a
       neighbour is never removed after it was written, and a raise
       anywhere puts every DSF, record and body back.

    ``here`` ``None`` routes nothing (one DSF, :func:`apply_plan`)."""
    with _lock.hold(plan.pack_root, allow_live_install=allow_live_install):
        # a body the pack cannot hold (a read-only folder) is written
        # whole, decided BEFORE anything is routed or restored
        plan, files = _writable(plan, files)
        plan, guests = _routed(plan, here, say, guest_ground)
        gone = {r for gp in guests for r in gp.new_resources()}
        by_res = {f.resource.replace("\\", "/"): f for f in files}
        writes = [_Write(plan, tuple(f for f in files
                                     if f.resource.replace("\\", "/") not in gone),
                         tuple(omit), seats)]
        writes += [_Write(gp, tuple(by_res[r] for r in gp.new_resources()
                                    if r in by_res),
                          _route.recorded_omit(gp.dsf_path, plan.pack_root))
                   for gp in guests]
        return _write_all(writes, tool, patch_dir=patch_dir,
                          allow_live_install=allow_live_install,
                          work_dir=work_dir, refresh_dump=refresh_dump,
                          engine_version=engine_version,
                          law_digest=law_digest, plan_key=plan_key,
                          gen_recipe=gen_recipe)


def _writable(plan: PlacementPlan, files: _t.Sequence
              ) -> tuple[PlacementPlan, list]:
    """``plan`` without the splits whose bodies the pack cannot hold
    (``split_guard.unwritable_splits``), and the files still written."""
    locked = _sg.unwritable_splits(plan, plan.pack_root)
    if not locked:
        return plan, list(files)
    plan = _sg.without_splits(plan, locked,
                              "split undone: the pack folder is read-only")
    keep = {r.replace("\\", "/")
            for r in plan.new_resources() + plan.new_facades() + plan.new_agps()}
    return plan, [f for f in files if f.resource.replace("\\", "/") in keep]


def _routed(plan: PlacementPlan, here: "_route.Tile | None",
            say: _t.Callable[[str], None],
            ground: "_t.Callable[[_route.Tile], str] | None" = None
            ) -> tuple[PlacementPlan, list[PlacementPlan]]:
    """``(plan for this DSF, guest plans)`` — ``tile_route.route`` over
    the neighbour DSFs that may be written (:func:`apply_routed` step 1)."""
    if here is None:
        return plan, []
    here = (int(here[0]), int(here[1]))
    has = _route._pack_has_dsf(plan.pack_root)
    routed, guests = _route.route(plan, here, has)
    refused: dict = {}
    for there in guests:
        dsf = _dsf.dsf_path_in_pack(plan.pack_root, there[0], there[1])
        _tp.repair(plan.pack_root, dsf)
        v = _bs.classify_dsf(dsf)
        if not v.may_write:
            refused[there] = _dw._stand_down_line(v)
    for there, why in refused.items():
        n = sum(len(s.bodies) for s in guests[there])
        say(f"{n} body(ies) standing on {_dsf.on_tile('', there)[1:]} could "
            f"not be written in its DSF ({why}); their placements are "
            f"written whole")
    if refused:
        routed, guests = _route.route(
            plan, here, lambda t: t not in refused and has(t))
    for there, splits in guests.items():
        say(f"{sum(len(s.bodies) for s in splits)} body(ies) of "
            f"{len(splits)} placement(s) stand on "
            f"{_dsf.on_tile('', there)[1:]}: written in its DSF")
    return routed, [_route.guest_plan(plan, here, t, sp,
                                      ground(t) if ground is not None else "")
                    for t, sp in guests.items()]


def _write_all(writes: _t.Sequence[_Write], tool: str, *, patch_dir: str,
               allow_live_install: bool, work_dir: str | None,
               refresh_dump: _t.Callable[[str], str | None] | None,
               engine_version: str, law_digest: str,
               plan_key: str, gen_recipe: _t.Mapping | None = None
               ) -> PlacementWriteResult:
    """:func:`apply_routed`'s writes: ``writes[0]`` is this tile's DSF,
    the rest its guests in neighbour DSFs (none for :func:`apply_plan`)."""
    own = writes[0]
    pack_root = own.plan.pack_root
    # a TORN pack (its DSF names bodies that are gone) is put back on its
    # original first, so neither the write nor its rollback keeps it torn
    mended = _tp.repair(pack_root, own.plan.dsf_path)
    for w in writes:
        v = _bs.classify_dsf(w.plan.dsf_path)
        if not v.may_write:
            raise _dw.BackupUnproven(_dw._stand_down_line(v))
    # ALL OR NOTHING: the restores remove the previous writes' bodies and
    # the new ones land before the DSFs that name them are encoded; a
    # raise anywhere puts the pack back as it was (PAKT 1.0.465, KLAX
    # 1.0.464: a failed encode left a DSF naming removed bodies).  Each
    # DSF is also kept for the build (#598, ``pack_journal.snapshot``).
    with _pj.transaction(pack_root, own.plan.dsf_path, new_bodies=own.minted()):
        for w in writes:
            _pj.snapshot(pack_root, w.plan.dsf_path, new_bodies=w.minted())
        restore = restore_pack_objects(pack_root,
                                       allow_live_install=allow_live_install,
                                       dsf_path=own.plan.dsf_path,
                                       icao=own.plan.icao)
        for w in writes[1:]:
            _dw.remove_cut_files(_dw.written_body_files(
                pack_root, w.plan.dsf_path, w.plan.icao))
        written = write_files(pack_root, [f for w in writes for f in w.files],
                              allow_live_install=allow_live_install)
        dsfs = [_dw.write_pack(pack_root, w.plan, tool,
                               allow_live_install=allow_live_install,
                               work_dir=work_dir, engine_version=engine_version,
                               law_digest=law_digest,
                               body_files=_bodies_of(w, written), omit=w.omit,
                               seats=w.seats, mend=False,
                               gen_recipe=gen_recipe if w is own else None)
                for w in writes]
    dsf = dsfs[0]
    plan = own.plan
    if mended is not None:
        dsf = _dc.replace(dsf, notes=(mended.line(),) + tuple(dsf.notes))
    if getattr(dsf, "plan", None) is not None:
        plan = dsf.plan          # #1246: a split the DSF refused is undone
    refreshed = None
    if refresh_dump is not None:
        # §3.6: the READ path keys its text dump on the DSF's mtime, which
        # the move above just changed — refresh it HERE, where the write
        # is known to have happened, never as a read-time side effect
        refreshed = refresh_dump(plan.dsf_path)
        for w in writes[1:]:
            refresh_dump(w.plan.dsf_path)
    # the restore is PROVENANCE (11f (1)): the plan beside the patch says
    # how many of the pack's objects were put back before it was written
    plan = _dc.replace(plan, provenance=_dc.replace(
        plan.provenance, counts={**dict(plan.provenance.counts), **restore.counts}))
    plan_path = _write_plan_json(plan, patch_dir, plan_key)
    own_written = _bodies_of(own, written)
    counts = dict(plan.counts())
    counts["files_written"] = len(own_written)
    counts.update(restore.counts)
    if len(writes) > 1:
        counts["guest_dsfs_written"] = len(writes) - 1
        counts["guest_bodies_written"] = len(written) - len(own_written)
    return PlacementWriteResult(plan, plan_path, own_written, dsf, refreshed,
                                counts, restore, tuple(dsfs[1:]))


def _bodies_of(w: _Write, written: _t.Sequence[str]) -> tuple[str, ...]:
    """The files of ``written`` that are ``w``'s bodies."""
    mine = {os.path.normcase(os.path.abspath(p)) for p in w.minted()}
    return tuple(p for p in written
                 if os.path.normcase(os.path.abspath(p)) in mine)


def _write_plan_json(plan: PlacementPlan, patch_dir: str, plan_key: str) -> str:
    """Step 5: ``o4_v2_placement_<key>.json`` beside the patch; ``""``
    without a patch folder."""
    if not patch_dir:
        return ""
    os.makedirs(patch_dir, exist_ok=True)
    plan_path = os.path.join(patch_dir, PLAN_FILENAME.format(icao=plan_key or plan.icao))
    with open(plan_path + ".tmp", "w", encoding="utf-8", newline="\n") as fh:
        json.dump(plan.to_dict(), fh, indent=1)
    os.replace(plan_path + ".tmp", plan_path)
    return plan_path
