"""THE DSF WRITE HALF — dump → edit → encode → verify → write (spec
``docs/specs/auto-patch-v2/object-placement-spec.md`` §3, §5; owner
RULINGS 2026-09-11b).

``airport/dsf.py`` READS the DSFTool text dump; this module EDITS it and
puts the re-encoded DSF back into the pack.  The edit is a find-and-
replace, exactly as the ruling says:

* an ``OBJECT_MSL idx lon lat z hdg`` / ``OBJECT_AGL idx lon lat z hdg``
  row of a PACK resource becomes ``OBJECT idx lon lat hdg`` — X-Plane's
  "on ground": the object's origin sits on the terrain under its anchor,
  so no seat computes anything (§5).  Stock/library resources are never
  touched (09z (2)).
* a split placement becomes N ``OBJECT`` rows, one per body, with
  ``OBJECT_DEF`` lines APPENDED for the new resources — never a
  renumbering of the existing defs, which every existing row indexes.
  :func:`write_pack` then drops each definition the edit left with no
  row (#678 — X-Plane loads every declared definition) through
  ``pack_art.omit_definitions``, the one renumbering.
* every other line is byte-identical, tokens and all: the coordinates
  are copied as TEXT (a KMCI dump spells them to 9 decimals, not the 7 a
  reformat would produce).

THE ROUND TRIP IS LOSSY, AND THIS IS THE MEASUREMENT THAT PINS IT
(KMCI ``+39-095.dsf``, 8,860 + 716 MSL + 1,016 AGL placements, 345
polygons, DSFTool 2.4.0-b1, 2026-09-11): dump → ``--text2dsf`` → dump
with NO EDIT AT ALL already differs in 25,656 body lines.  A DSF stores
coordinates in 16-bit pools, so re-encoding REQUANTISES every number and
REPOOLS the file:

===========================  ==================  =====================
quantity                     measured max drift  pinned tolerance
===========================  ==================  =====================
lon / lat                    4.77e-07 deg        ``TOL_DEG`` 2e-06
  (= 0.03125 deg pool span / 65535, ~0.04 m)
heading                      0.005493 deg        ``TOL_HEADING_DEG`` 0.011
  (= 360 / 65535)
elevation (MSL / AGL)        0.031067 m          ``TOL_ELEV_M`` 0.0625
  (= 2047.96875 / 65535)
row ORDER                    ``OBJECT`` rows and whole polygons are
                             REORDERED by the encoder; the per-keyword
                             counts and the def lists are not.
FILTER                       a filter command is STATE: ``-1`` is the
                             default, the encoder emits the default rows
                             ahead of any ``FILTER`` line and drops one
                             that became redundant.  Compared as the
                             filter IN FORCE per placement / polygon,
                             never as a row sequence (OTHH, 11e).
comments                     ``# file:`` names the encoded path and the
                             ``# pool`` block is regenerated wholesale.
===========================  ==================  =====================

So "identical" CANNOT mean byte-identical text, and a byte diff is not a
verification — it is noise 25,656 lines deep.  :func:`verify_roundtrip`
is what identical means here:

1. every non-comment line that is not a placement or a polygon row —
   the header, ``PROPERTY``, ``FILTER``, ``OBJECT_DEF``, ``POLYGON_DEF``
   — equal IN ORDER, token for token (the def lists are the indices
   every row depends on);
2. the placements equal as a MULTISET per ``(keyword, def index)``,
   matched nearest-first, every matched pair inside the tolerances
   above, none unmatched;
3. the polygons equal as a multiset of ``(def index, param, coords per
   point, per-winding point counts)``, and the ROAD NETWORK as a
   multiset of ``(net def, subtype, shape-point count)`` segments
   matched on both endpoints inside ``TOL_DEG`` — the encoder reorders
   segments, RENUMBERS their node ids (LEMD: node 249 -> 243 on an
   untouched round trip) and may emit one end-first.

One structural row is NOT compared token for token: ``HEIGHTS quantum
base``, the scale of the object pools' elevation plane.  Its quantum is
compared BY ENCODABLE RANGE (#131, #166, #181) — the printed text is not
a function of the DSF, and a re-pool that still carries every elevated
row is RECORDED, not refused.  :func:`_heights_reconciled` is the one
site that decides it and carries the measurements.

The write itself follows the OBJ discipline of v1's ``object_rebake``: the pristine DSF is kept once as
``<name>.dsf.anchor_bak`` and is the SOURCE of every later edit, so a
rerun is idempotent and cannot stack; a provenance record
``o4_placement_provenance.json`` lands beside it.

LANE SAFETY (§3.5): :func:`write_pack` REFUSES a pack under a live
X-Plane installation unless the caller passes ``allow_live_install``.
The app's driver passes it; a lane copies the pack to its scratch.

THE CONSUMERS (spec §3.6, the RULE column this module owns):

===============================  ======================================
consumer                         rule
===============================  ======================================
the dump cache (mtime-keyed,     the write CHANGES the DSF's mtime, so
``find_text_dump`` refuses a     the old dump is refused by the 09ac
stale dump — 09ac)               freshness rule on its own.  The fresh
                                 text is returned as
                                 ``WriteResult.dump_text_path``; the
                                 CALLER installs it, because the mod
                                 cache is the shared data repo and a
                                 write there is a ``--refresh-data``
                                 act, never a build side effect.
``airport/dsf.read_dump``        reads the written DSF unchanged: the
                                 new ``OBJECT_DEF``s are appended, so
                                 every existing index still resolves,
                                 and each converted row now parses as
                                 ``kind="OBJECT"``, ``elevation=None``.
``o4_object_anchor_worklist``    v1's seat worklist: the converted
                                 placements no longer carry an
                                 elevation to correct — retired with
                                 the seat (spec §8), not fed.
``seat_feet_census``             §7's ``--placement-plan`` reads the
                                 plan, not this module.
``tools/reanchor_dsf_objects``   writes ``.obj`` files ONLY, never a
                                 DSF: no second writer exists, and this
                                 module stays the only one.
the Swift app's console lines    the counts of ``WriteResult.counts``.
===============================  ======================================
"""
from __future__ import annotations

import dataclasses as _dc
import hashlib
import json
import math
import os
import re
import shutil
import struct
import tempfile
import typing as _t
from bisect import bisect_left

import O4_DSFTool as _dsftool
from O4_DSFTool import DsfToolError

from ..model.placement import (BACKUP_SUFFIX, CONVERTIBLE_KINDS,
                               HIDDEN, KIND_AGL, KIND_MSL, KIND_ON_GROUND, POOL_QUANTA,
                               PROVENANCE_FILENAME, TOL_DEG, PlacementPlan)
from . import authored_landing as _al
from . import backup_state as _bs
from . import dsf as _dsf
from . import dsf_additions as _add
from . import dsf_commands as _cmds
from . import dsf_dump_key as _dk
from . import dsf_heights as _dh
from . import generated_pack as _gen
from . import generated_tile as _gt
from . import pack_art as _pa
from . import pack_drapes as _pd
from . import pack_forests as _pf
from . import pack_health as _ph
from . import pack_optimise as _po
from . import split_guard as _sg
from . import user_seats as _us
from .backup_state import BackupUnproven, State, pristine_dsf_path
from .body_files import _body_paths, remove_cut_files, written_body_files
from .dsf_dump import dump
from .dsf_rows import duplicate_rows, placement_rows
from .file_hash import sha256_file
from .pack_lock import live_install_roots  # #1884 r2 B3: one definition, beside the pack lock

# ``pristine_dsf_path``, ``dump``, ``placement_rows``, ``duplicate_rows``
# and the body-file names are the READ side, re-exported under the names
# the writer-side callers use (#1901): the patch build imports them from
# their own modules, so a change here never keys a terrain re-solve.

__all__ = ["conversions_for_dump", "TOL_DEG", "TOL_HEADING_DEG", "TOL_ELEV_M",
           "pool_tolerances",
           "PLACEMENT_KINDS", "RoundTripReport", "WriteResult", "placement_rows",
           "edit_dump", "dump", "encode", "verify_roundtrip", "write_pack",
           "DSFTOOL_LINE_MAX", "text_properties", "replace_properties",
           "live_install_roots", "pristine_dsf_path", "written_body_files",
           "BackupUnproven", "DsfToolError"]


#: The three placement rows (``airport/dsf.read_dump``'s grammar).
PLACEMENT_KINDS = (KIND_ON_GROUND, KIND_MSL, KIND_AGL)

#: The pinned round-trip tolerances (the table above: ~4x the measured
#: drift, which is one 16-bit quantum of the widest pool seen).  They are
#: FLOORS: :func:`pool_tolerances` widens the position and heading ones to
#: the resolution of the DSF's OWN pools (#60).
#: ``TOL_DEG`` and ``POOL_QUANTA`` are defined in ``model/placement`` (the
#: coordinate quantum a placement law must stand clear of, issue #527)
#: and read here by their writer's name.
TOL_HEADING_DEG = 0.011
TOL_ELEV_M = 0.0625
#: Quanta of drift a round trip is allowed per coordinate — the pinned
#: ``TOL_DEG``'s own derivation (2e-6 ~ 4 x 0.03125 / 65535).  MEASURED
#: (#60 sweep, 2026-09-27): 2 quanta of position on 0.125 deg pools
#: (simHeaven ``+46+007``, 3.81e-06 deg) and 3 quanta of heading between
#: two objects 4.8e-07 deg apart whose headings differ by 2 quanta
#: (Global Airports ``+39-095``) — both inside 4.
POOL_QUANTA_ALLOWED = 4.0

def pool_tolerances(*texts: str) -> tuple[float, float]:
    """``(tol_deg, tol_heading_deg)`` for comparing dumps whose ``# pool``
    headers are in ``texts`` (#60): :data:`POOL_QUANTA_ALLOWED` quanta of
    the WIDEST pool plane of each quantity, never below the pinned floors.

    A pool line is ``# pool N: p=P s=S  span0 off0  span1 off1 ...``.
    Planes 0 and 1 are longitude / latitude in every DSF pool; plane 2 is
    a HEADING where its span is 360 (object pools — a polygon's or a
    road's third plane is something else and is not read).  The encoder
    RE-POOLS the file, so the re-dumped text's pools count as much as the
    source's: pass both."""
    span_deg = 0.0
    span_heading = 0.0
    for text in texts:
        for planes, vals in _dh.pool_header(text):
            spans = vals[0:2 * planes:2]
            if len(spans) >= 2:
                span_deg = max(span_deg, abs(spans[0]), abs(spans[1]))
            if len(spans) >= 3 and abs(abs(spans[2]) - 360.0) < 1e-6:
                span_heading = max(span_heading, 360.0)
    k = POOL_QUANTA_ALLOWED / POOL_QUANTA
    return (max(TOL_DEG, k * span_deg), max(TOL_HEADING_DEG, k * span_heading))



#: WHERE DSFTool COMES FROM: the CALLER passes it.  ``auto_patch_v2``
#: imports no v1 module and reads no environment variable (the package
#: hygiene twin ``test_model.test_no_v1_import_no_env_gate_no_geometry_in_model``
#: enforces both), so the binary is resolved by whoever owns the install
#: — v1's v1's ``dsf_reader`` resolver in the engine, the
#: same call in ``tools/dsf_placement_diff.py`` and in the twins.  One
#: resolver, passed down, never a second one here.


# ── §5: which placements convert ────────────────────────────────────────

def conversions_for_dump(dump_obj: _t.Any, pack_root: str | None = None,
                         library_index: _t.Mapping[str, str] | None = None,
                         *, convert_agl: _t.AbstractSet[int] = frozenset()
                         ) -> tuple[list, list]:
    """``(conversions, kept)`` for a ``airport/dsf.DsfDump`` (§5).

    EVERY ``OBJECT_MSL`` placement converts to on-ground — pack-authored
    AND stock library resources alike (owner RULINGS 2026-09-11d: "it's
    only changing the placement, not modifying the object, and this will
    then allow them to sit on the new terrain better"; 09z (2) forbids
    REWRITING a library object, never placing it).  An ``OBJECT_AGL`` row
    does NOT (owner RULINGS 2026-10-14g (1), narrowing 09-11b): its height
    above ground is the author's statement about OUR terrain, not a
    hard-coded elevation, so it is kept as authored (the car on the deck,
    the pallet on its rack, the beacon on its mast).  Nothing is kept
    here: the ``Kept`` reasons belong to the SPLIT (§4 — a stock object
    is never split or re-anchored).  A placement that is already
    ``OBJECT`` or ``OBJECT_AGL`` is not listed at all — except the AGL
    rows the caller names in ``convert_agl`` (a §18 RE-SEATED row, whose
    seat is the law's and not the author's: "§18 walls/pits stay as they
    are", 14g).  A SINK (``authored_landing.is_sink``, a negative column)
    is NOT converted either (#1214 round 3, R2): stripping it without a
    seat lifted LFPG's hard deck H17 from AGL -2.30 to the ground, +2.3 m;
    the split seats a sink, and an unsplit one keeps the author's row.

    An ``OBJECT_MSL`` that is a genuine flying object is not
    distinguishable from the DSF; the law is on-ground for every
    absolute placed, and the owner's sim read is the acceptance."""
    from ..model.placement import Conversion
    conversions: list = []
    kept: list = []
    for i, p in enumerate(dump_obj.placements):
        if p.kind != KIND_MSL and not (p.kind == KIND_AGL and i in convert_agl):
            continue
        conversions.append(Conversion(i, p.def_path, p.lon, p.lat,
                                      p.heading_deg, p.kind,
                                      0.0 if p.elevation is None else p.elevation))
    return conversions, kept


# ── the text edit (pure) ────────────────────────────────────────────────

def _object_defs(lines: _t.Sequence[str]) -> tuple[list[str], int]:
    """The ``OBJECT_DEF`` paths in order and the line index AFTER the
    last one (where new defs are appended; a dump declaring none gets
    them where DSFTool lists them, ``dsf_additions.def_insert_at``)."""
    defs: list[str] = []
    last = -1
    for i, raw in enumerate(lines):
        if raw.startswith("OBJECT_DEF"):
            defs.append(raw[len("OBJECT_DEF"):].strip())
            last = i
    return defs, (last + 1 if defs else _add.def_insert_at(lines, "OBJECT_DEF"))


def _facade_rows(lines: _t.Sequence[str], plan: PlacementPlan
                 ) -> tuple[dict[int, list[str]], list[str], int]:
    """#2042: the ``BEGIN_POLYGON`` rows the plan's facade seats re-point
    at their lowered copies — ``{line index: new row}`` — the ``POLYGON_DEF``
    rows to append and the line index after the last ``POLYGON_DEF``.
    Raises ``ValueError`` when a seat does not describe this dump."""
    seats = {f.index: f for f in getattr(plan, "facade_seats", ())}
    if not seats:
        return {}, [], -1
    defs: list[str] = []
    after = -1
    new_res = plan.new_facades()
    out: dict[int, list[str]] = {}
    ordinal = 0
    for i, raw in enumerate(lines):
        if raw.startswith("POLYGON_DEF"):
            defs.append(raw[len("POLYGON_DEF"):].strip())
            after = i + 1
        elif raw.startswith("BEGIN_POLYGON"):
            toks = raw.split()
            if len(toks) < 4:
                continue
            seat = seats.get(ordinal)
            ordinal += 1
            if seat is None:
                continue
            if defs[int(toks[1])] != seat.resource:
                raise ValueError(f"polygon {seat.index}: dump definition "
                                 f"{defs[int(toks[1])]!r}, plan says "
                                 f"{seat.resource!r}")
            toks[1] = str(len(defs) + new_res.index(seat.new_resource))
            out[i] = [" ".join(toks) + _eol(lines)]
    missing = sorted(set(seats) - set(range(ordinal)))
    if missing:
        raise ValueError(f"plan names polygons this dump does not have: "
                         f"{missing[:8]} (dump has {ordinal})")
    return out, [f"POLYGON_DEF {r}{_eol(lines)}" for r in new_res], after


def _agp_defs(plan: PlacementPlan, by_ordinal: _t.Mapping[int, tuple],
              defs: _t.Sequence[str], edited: _t.AbstractSet[int], first: int,
              pack_root: str | None) -> dict[int, str]:
    """#2090: ``{placement ordinal: new OBJECT_DEF index}`` for the plan's
    lifted ``.agp`` rows (the copies are appended from index ``first``).
    Raises ``ValueError`` when a seat does not describe this dump, or
    names a row that is split, row-seated or dropped."""
    from .obj8 import same_resource
    seats = getattr(plan, "agp_seats", ())
    if not seats:
        return {}
    order = plan.new_agps()
    out: dict[int, str] = {}
    for a in seats:
        if a.index not in by_ordinal:
            raise ValueError(f"plan names an .agp row this dump does not have: "
                             f"{a.index}")
        if a.index in edited:
            raise ValueError(f".agp row {a.index} is also split, row-seated "
                             f"or dropped")
        toks = by_ordinal[a.index][1]
        if toks[0] not in (KIND_ON_GROUND, KIND_MSL):
            raise ValueError(f".agp row {a.index}: a {toks[0]} row is never "
                             f"lifted (Q-31: on the ground only)")
        res = defs[int(toks[1])]
        if not same_resource(res, a.resource, pack_root):
            raise ValueError(f".agp row {a.index}: dump resource {res!r}, plan "
                             f"says {a.resource!r}")
        out[a.index] = str(first + order.index(a.new_resource))
    return out


def _eol(lines: _t.Sequence[str]) -> str:
    for raw in lines:
        if raw.endswith("\r\n"):
            return "\r\n"
        if raw.endswith("\n"):
            return "\n"
    return "\n"


def _num(x: float, places: int) -> str:
    return f"{x:.{places}f}"


def _body_row(toks: _t.Sequence[str], b: _t.Any, def_index: int) -> str:
    """One body's row.  On-ground, unless the plan says the body KEEPS the
    author's lift (owner RULINGS 2026-10-14g (1), ``Body.lift_m``): then
    ``OBJECT_AGL`` with the authored row's elevation token copied verbatim
    — which must be the lift the plan decided on.  A body the plan seats
    by its ROW (#1903, ``Body.msl_z``) is ``OBJECT_MSL`` at that height.
    A stage-5 body (V5, ``Body.row_agl``: its file keeps the pristine y)
    is ``OBJECT_AGL`` at ``row_agl``; an authored lift's token is still
    checked against the dump row."""
    head = (KIND_ON_GROUND, str(def_index), _num(b.anchor.lon, 9),
            _num(b.anchor.lat, 9))
    hdg = _num(b.anchor.heading_deg, 6)
    msl = getattr(b, "msl_z", None)
    if msl is not None:
        return " ".join((KIND_MSL,) + head[1:] + (_num(float(msl), 4), hdg))
    lift = float(getattr(b, "lift_m", 0.0) or 0.0)
    agl = getattr(b, "row_agl", None)
    if not lift:
        if agl is not None:          # stage 5 (V5): the row carries the seat
            return " ".join((KIND_AGL,) + head[1:] + (_num(float(agl), 4), hdg))
        return " ".join(head + (hdg,))
    if toks[0] != KIND_AGL or len(toks) < 5 or abs(float(toks[4]) - lift) > 1e-6:
        raise ValueError(f"body {b.new_resource}: plan keeps lift {lift} but the "
                         f"dump row is {' '.join(toks[:5])!r}")
    tok = toks[4] if agl is None else _num(float(agl), 4)
    return " ".join((KIND_AGL,) + head[1:] + (tok, hdg))


def _guest_row(b: _t.Any, def_index: int) -> str:
    """One GUEST body's row (#1884): its placement is a row of another
    tile's DSF, so there is no authored row to copy a token from.
    On-ground, unless the plan seats it by its row (``msl_z``), keeps the
    author's lift (``lift_m``) or lifts a stage-5 body (``row_agl``),
    written as the number itself."""
    head = (str(def_index), _num(b.anchor.lon, 9), _num(b.anchor.lat, 9))
    hdg = _num(b.anchor.heading_deg, 6)
    msl = getattr(b, "msl_z", None)
    if msl is not None:
        return " ".join((KIND_MSL,) + head + (_num(float(msl), 4), hdg))
    agl = getattr(b, "row_agl", None)
    lift = float(agl if agl is not None else (getattr(b, "lift_m", 0.0) or 0.0))
    if lift or agl is not None:
        return " ".join((KIND_AGL,) + head + (_num(lift, 4), hdg))
    return " ".join((KIND_ON_GROUND,) + head + (hdg,))


def _mark_row_at(lines: _t.Sequence[str]) -> int:
    """Where the ownership mark goes: AFTER the last ``PROPERTY`` row.
    ``-1`` when the dump has no property atom at all (then no mark is
    written — there is nowhere in-band to put one)."""
    last = -1
    for i, raw in enumerate(lines):
        if raw.startswith("PROPERTY "):
            last = i
    return last + 1 if last >= 0 else -1


def edit_dump(text: str, plan: PlacementPlan,
              engine_version: str = "",
              also_drop: _t.AbstractSet[int] = frozenset(),
              pack_root: str | None = None) -> str:
    """The edited dump text (§3.2).  Pure: no I/O, no DSFTool.

    §12a: ONE row is added — ``PROPERTY o4/placement_rewrite
    <engine_version>``, after the last ``PROPERTY``.  It is the IN-BAND
    OWNERSHIP MARK: the backup never carries it (the dump is always taken
    from the pristine file), so it is added exactly once per write, the
    round-trip verify sees it on both sides, and ``backup_state`` can
    answer "is this file ours?" from the FILE when the record is lost.

    Raises ``ValueError`` when the plan does not describe THIS dump — a
    placement index past the end, a ``kind_before`` or ``resource`` that
    is not what the row says, an index both converted and split.  A
    stale plan silently editing the wrong rows is the failure this
    refuses.

    ``also_drop`` (issue #1707 D1) is more placement ordinals to delete:
    the duplicates the user's "Optimise pack" drops
    (``pack_optimise.dedupe``).  None may be a row the plan edits.

    ``pack_root`` lets a row's VIRTUAL definition match the pack file the
    plan records (``obj8.same_resource``: the pack's own ``library.txt``
    is read, memoised, only for a definition that is not the file)."""
    from .obj8 import same_resource
    lines = text.splitlines(keepends=True)
    rows = placement_rows(lines)
    by_ordinal = {o: (i, toks) for o, i, toks in rows}
    defs, append_at = _object_defs(lines)

    conv = {c.index: c for c in plan.conversions}
    spl = {s.placement.index: s for s in plan.splits}
    # §16g (5) (owner RULINGS 2026-09-13bw): the placements seated by
    # their ROW.  A row here is NEITHER converted nor split — the three
    # edits are disjoint by construction and the refusals below say so.
    msl = {m.index: m for m in getattr(plan, "msl_seats", ())}
    clash = sorted((set(msl) & set(conv)) | (set(msl) & set(spl)))
    if clash:
        raise ValueError(f"placements both row-seated and converted/split: "
                         f"{clash[:8]}")
    both = sorted(set(conv) & set(spl))
    if both:
        raise ValueError(f"placements both converted and split: {both}")
    missing = sorted((set(conv) | set(spl) | set(msl)) - set(by_ordinal))
    if missing:
        raise ValueError(f"plan names placements this dump does not have: "
                         f"{missing[:8]} (dump has {len(rows)})")

    for idx, c in conv.items():
        _i, toks = by_ordinal[idx]
        if toks[0] != c.kind_before:
            raise ValueError(f"placement {idx}: dump row is {toks[0]}, plan says "
                             f"{c.kind_before}")
        res = defs[int(toks[1])]
        if c.resource and not same_resource(res, c.resource, pack_root):
            raise ValueError(f"placement {idx}: dump resource {res!r}, plan says "
                             f"{c.resource!r}")
    for idx, s in spl.items():
        _i, toks = by_ordinal[idx]
        res = defs[int(toks[1])]
        if (s.placement.resource
                and not same_resource(res, s.placement.resource, pack_root)):
            raise ValueError(f"placement {idx}: dump resource {res!r}, plan says "
                             f"{s.placement.resource!r}")
        # #1884: a split with NO body is a placement every body of which
        # stands on another tile (``airport/tile_route``): its row goes,
        # and the object is drawn by its guest rows in that tile's DSF

    # §15 (4): a split replaces EVERY row of its placement, not one of
    # them.  The first row of a duplicate group takes the body rows (the
    # object is drawn once); the rest are DELETED, so none survives to
    # draw the un-split object at the datum.
    dups = duplicate_rows(lines, set(spl))
    drop = {o for others in dups.values() for o in others}
    edited_too = sorted(set(also_drop) & (set(conv) | set(spl) | set(msl)))
    if edited_too:
        raise ValueError(f"optimise drops placements the plan edits: "
                         f"{edited_too[:8]}")
    drop |= set(also_drop)
    if drop & set(conv):
        raise ValueError(f"placements both split-duplicate and converted: "
                         f"{sorted(drop & set(conv))[:8]}")

    eol = _eol(lines)
    new_res = plan.new_resources()
    new_index = {r: len(defs) + k for k, r in enumerate(new_res)}
    # #2090: an .agp row re-pointed at its lifted copy, kept on the ground
    agp_def = _agp_defs(plan, by_ordinal, defs, set(spl) | set(msl) | drop,
                        len(defs) + len(new_res), pack_root)
    new_res = new_res + getattr(plan, "new_agps", tuple)()

    edits: dict[int, list[str]] = {}
    for o, i, toks in rows:
        if o in drop:
            edits[i] = []                       # §15 (4): one placement
        elif o in conv:
            # OBJECT_MSL/AGL idx lon lat z hdg -> OBJECT idx lon lat hdg
            # (tokens copied verbatim: no coordinate is re-formatted)
            hdg = toks[5] if len(toks) > 5 else "0.000000"
            edits[i] = [" ".join((KIND_ON_GROUND, agp_def.get(o, toks[1]), toks[2],
                                  toks[3], hdg)) + eol]
        elif o in msl and msl[o].why == HIDDEN:
            edits[i] = []                       # #1914 A7: a hidden cut shell
        elif o in msl:
            # §16g (5): OBJECT_MSL idx lon lat z hdg — the elevation the
            # unit's plane (or the surface) has at this placement, on the
            # row, so one file serves N anchors at N seats
            m = msl[o]
            edits[i] = [" ".join((KIND_MSL, toks[1], _num(m.lon, 9),
                                  _num(m.lat, 9), _num(m.elevation, 4),
                                  _num(m.heading_deg, 6))) + eol]
        elif o in spl:
            edits[i] = [_body_row(toks, b, new_index[b.new_resource]) + eol
                        for b in spl[o].bodies]
        elif o in agp_def:
            edits[i] = [" ".join([toks[0], agp_def[o]] + list(toks[2:])) + eol]

    poly_rows, poly_defs, poly_at = _facade_rows(lines, plan)
    edits.update(poly_rows)
    # #1884: the GUEST bodies (another tile's placements standing on this
    # one) are new rows, after the last placement row of the dump
    guest_rows = [_guest_row(b, new_index[b.new_resource]) + eol
                  for g in getattr(plan, "guests", ()) for b in g.bodies]
    guest_at = rows[-1][1] + 1 if rows else append_at

    mark_at = _mark_row_at(lines)
    mark = (f"PROPERTY {_bs.OWNERSHIP_PROPERTY} "
            f"{engine_version or 'unknown'}{eol}")
    out: list[str] = []
    for i, raw in enumerate(lines):
        if i == mark_at:
            out.append(mark)
        if i == append_at and new_res:
            out.extend(f"OBJECT_DEF {r}{eol}" for r in new_res)
        if i == poly_at:
            out.extend(poly_defs)
        if i == guest_at:
            out.extend(guest_rows)
        out.extend(edits.get(i, (raw,)))
    if mark_at >= len(lines):
        out.append(mark)
    if new_res and append_at >= len(lines):
        out.extend(f"OBJECT_DEF {r}{eol}" for r in new_res)
    if poly_at >= len(lines):
        out.extend(poly_defs)
    if guest_at >= len(lines):
        out.extend(guest_rows)
    return "".join(out)



# ── DSFTool ─────────────────────────────────────────────────────────────
# The launch itself is ``O4_DSFTool.run`` — the one launcher, shared with
# the overlay step (#591); the names below are this module's handles on it.
_run = _dsftool.run
_exit_in_words = _dsftool.exit_in_words
#: The module the launcher spawns through — where a twin stands in for
#: the DSFTool child (``monkeypatch.setattr(dsf_write.subprocess, "run", …)``).
subprocess = _dsftool.subprocess


#: DSFTool 2.4's TEXT READER holds a line in a 512-byte buffer: a longer
#: line is CUT at 511 characters on ``--text2dsf`` and the rest is lost,
#: while ``--dsf2text`` writes any length (#23, measured on PHNY's
#: ``+20-157.dsf``, DSFTool 2.4.0-b1, 2026-09-25: a 596-character
#: ``PROPERTY sim/exclude_net`` polygon came back 511 characters long on
#: an UNEDITED dump -> encode -> dump, every other row identical; the
#: untouched DSF dumps byte-identically twice).  A pack authored in WED
#: carries such rows; the lost tail is a broken exclusion polygon, so the
#: round-trip verify was right to refuse it.
DSFTOOL_LINE_MAX = 511


def text_properties(text: str) -> list[tuple[str, str]]:
    """The ``PROPERTY name value`` rows of a dump, in order, the value
    taken VERBATIM (everything after the single separating space)."""
    out: list[tuple[str, str]] = []
    for raw in text.splitlines():
        if raw.startswith("PROPERTY "):
            rest = raw[len("PROPERTY "):]
            name, _sep, value = rest.partition(" ")
            out.append((name, value))
    return out


def _rewrite_strings(dsf_path: str, parent: bytes, child: bytes,
                     strings: _t.Sequence[str]) -> None:
    """Rewrite the ``parent``/``child`` string-table atom of an
    UNCOMPRESSED DSF (ids as stored, byte-reversed) so it holds exactly
    ``strings``, each null-terminated, and fix the parent's length and the
    trailing MD5.  No other byte moves: DSF atoms reference each other by
    INDEX, never by file offset."""
    with open(dsf_path, "rb") as fh:
        buf = fh.read()
    if buf[:8] != b"XPLNEDSF" or len(buf) < 28:
        raise ValueError(f"{dsf_path}: not an uncompressed DSF")
    body_end = len(buf) - 16
    top = [a for a in _cmds.atoms(buf, 12, body_end) if a[0] == parent]
    if len(top) != 1:
        raise ValueError(f"{dsf_path}: {len(top)} {parent[::-1].decode()} atoms")
    _hid, hoff, hlen = top[0]
    kids = [a for a in _cmds.atoms(buf, hoff + 8, hoff + hlen) if a[0] == child]
    if len(kids) != 1:
        raise ValueError(f"{dsf_path}: {len(kids)} {child[::-1].decode()} atoms")
    _pid, poff, plen = kids[0]
    payload = b"".join(x.encode("utf-8", "surrogateescape") + b"\0" for x in strings)
    new_kid = struct.pack("<4sI", child, 8 + len(payload)) + payload
    body = buf[hoff + 8:poff] + new_kid + buf[poff + plen:hoff + hlen]
    out = (buf[:hoff] + struct.pack("<4sI", parent, 8 + len(body)) + body
           + buf[hoff + hlen:body_end])
    out += hashlib.md5(out).digest()
    with open(dsf_path, "wb") as fh:
        fh.write(out)


def replace_properties(dsf_path: str, props: _t.Sequence[tuple[str, str]]
                       ) -> None:
    """Rewrite the ``HEAD/PROP`` atom of an UNCOMPRESSED DSF so it holds
    exactly ``props`` (null-terminated name, value pairs)."""
    _rewrite_strings(dsf_path, b"DAEH", b"PORP",
                     [x for n, v in props for x in (n, v)])


#: The ``DEFN`` child atom (as stored) of each definition row keyword.
DEF_ATOMS = {"TERRAIN_DEF": b"TRET", "OBJECT_DEF": b"TJBO",
             "POLYGON_DEF": b"YLOP", "NETWORK_DEF": b"WTEN",
             "RASTER_DEF": b"NMED"}


def _text_defs(text: str) -> dict[str, list[str]]:
    """The definition paths of a dump by keyword, in order, each taken
    VERBATIM (everything after the keyword's single separating space)."""
    out: dict[str, list[str]] = {}
    for raw in text.splitlines():
        kw, _sep, rest = raw.rstrip("\r\n").partition(" ")
        if kw in DEF_ATOMS:
            out.setdefault(kw, []).append(rest)
    return out


def _replace_defs(dsf_path: str, defs: _t.Mapping[str, _t.Sequence[str]]) -> None:
    """Rewrite the ``DEFN`` string tables of ``defs``' keywords so each
    holds exactly those paths, in order (:func:`_text_defs`)."""
    for kw, paths in defs.items():
        _rewrite_strings(dsf_path, b"NFED", DEF_ATOMS[kw], paths)


def _reader_cuts(raw: str) -> bool:
    """Does DSFTool 2.4's TEXT READER cut this row?  A row over
    :data:`DSFTOOL_LINE_MAX` (#23), or a row with a ``#`` anywhere: the
    reader takes ``#`` as the start of a comment wherever it stands
    (measured, DSFTool 2.4.0-b1, 2026-11-06: ``POLYGON_DEF Ground
    Textures/RWY#/Arrow.pol`` came back ``Ground Textures/RWY`` -- CYHM's
    round-trip refusal; a pack path may carry a ``#``)."""
    return len(raw) > DSFTOOL_LINE_MAX or "#" in raw


def encode(text_path: str, dsf_out: str, tool: str) -> str:
    """``DSFTool --text2dsf`` into ``dsf_out``; returns it.

    A row DSFTool's reader cuts (:func:`_reader_cuts`: too long, or a
    ``#`` in it) is repaired after the encode when it is a ``PROPERTY``
    row (the ``HEAD/PROP`` atom, :func:`replace_properties`, #23) or a
    definition row (its ``DEFN`` string table, :func:`_replace_defs`):
    both atoms are string tables written from the text's rows verbatim.
    Any OTHER row that long has no repair and is refused before the
    encode -- a silently shortened def path or command is not a write; a
    ``#`` on any other row is a trailing comment (``HEIGHTS ... # max
    encodeable``), DSFTool's own."""
    if not tool or not os.path.isfile(tool):
        raise RuntimeError(f"DSFTool binary required, got {tool!r}")
    with open(text_path, "r", encoding="utf-8", errors="surrogateescape") as fh:
        text = fh.read()
    long_props = False
    cut_defs: set[str] = set()
    for n, raw in enumerate(text.splitlines(), 1):
        if raw.lstrip().startswith("#") or not _reader_cuts(raw):
            continue
        kw = raw.partition(" ")[0]
        if kw == "PROPERTY":
            long_props = True
        elif kw in DEF_ATOMS:
            cut_defs.add(kw)
        elif len(raw) <= DSFTOOL_LINE_MAX:
            continue        # a trailing comment, as DSFTool writes one
        else:
            raise RuntimeError(
                f"{text_path}:{n}: {len(raw)}-character row, DSFTool's "
                f"text reader keeps {DSFTOOL_LINE_MAX}: {raw[:60]!r}")
    os.makedirs(os.path.dirname(os.path.abspath(dsf_out)) or ".", exist_ok=True)
    _run([tool, "--text2dsf", text_path, dsf_out], writes=dsf_out)
    if not os.path.isfile(dsf_out):
        raise RuntimeError(f"DSFTool wrote no DSF at {dsf_out}")
    if long_props:
        replace_properties(dsf_out, text_properties(text))
    if cut_defs:
        defs = _text_defs(text)
        _replace_defs(dsf_out, {kw: defs[kw] for kw in cut_defs})
    return dsf_out


# ── the verification ────────────────────────────────────────────────────

@_dc.dataclass(frozen=True)
class RoundTripReport:
    """What the re-dump of the encoded DSF says about the edited text."""

    ok: bool
    placements: int
    unmatched: int
    max_deg: float
    max_heading_deg: float
    max_elev_m: float
    findings: tuple[str, ...] = ()
    #: #166/#181: ``"<expected> -> <actual>"`` when the re-dump's
    #: ``HEIGHTS`` quantum differs from the edited text's and was accepted
    #: as a PURE RE-POOL (it still encodes every elevated row that
    #: remains); ``""`` when the two texts agreed.  The write report
    #: carries it so a re-pool is a RECORD, never a silent pass.
    heights_repool: str = ""

    def to_dict(self) -> dict[str, _t.Any]:
        return _dc.asdict(self)


def _split_rows(text: str) -> tuple[list[list[str]], dict, list[tuple], dict]:
    """``(structural rows, placements, polygon shapes, road segments)``.

    The encoder REORDERS placements, whole polygons and whole road
    segments, and RENUMBERS the network's node ids, so those three never
    compare in order or by id — only as multisets (measured: LEMD's
    ``+40-004.dsf``, 7,218 segments, node 249 -> 243 on an untouched
    round trip)."""
    struct: list[list[str]] = []
    places: dict[tuple[str, int, str], list[tuple[float, ...]]] = {}
    polys: list[tuple] = []
    segs: dict[tuple, list[tuple[float, ...]]] = {}
    cur: list | None = None
    seg: list | None = None
    #: THE FILTER IS STATE, NOT A ROW (measured at OTHH 2026-09-11e): a
    #: ``FILTER`` command sets the filter in force for the rows that
    #: follow, and ``-1`` IS the default (no filter) — so the encoder
    #: emits the default rows first, ahead of any ``FILTER`` line, and
    #: drops a ``FILTER -1`` that has become redundant.  Converting every
    #: elevated row to on-ground does exactly that: OTHH's 36 rows under
    #: an explicit ``FILTER -1`` came back in the default region and the
    #: dump lost two structural rows (2642 -> 2640) with every row's
    #: filter intact.  Comparing the FILTER ROWS in order therefore reads
    #: a canonicalisation as a loss; what must be preserved — and what is
    #: compared here — is the filter IN FORCE at each placement and each
    #: polygon.
    filt = "-1"
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s[0] == "#":
            continue
        toks = s.split()
        kw = toks[0]
        if kw == HEIGHTS_KEYWORD:
            # the encoder's DERIVED height pool (quantum, base, comment):
            # its base follows the elevations that remain, so converting
            # every MSL row moves it (measured: "-9.0" -> "0.0" on KMCI
            # under RULINGS 2026-09-11d).  The quantum is the invariant
            # WHILE an elevated row remains — :func:`compare_dumps` drops
            # it when none does (#131).
            struct.append(toks[:2])
            continue
        if kw == "FILTER" and len(toks) >= 2:
            filt = "-1" if toks[1] == "-1" else toks[1]
            continue
        if kw in PLACEMENT_KINDS:
            try:
                key = (kw, int(toks[1]), filt)
                places.setdefault(key, []).append(tuple(float(x) for x in toks[2:]))
            except ValueError:
                struct.append(toks)
            continue
        if kw == "BEGIN_SEGMENT" and len(toks) >= 6:
            # BEGIN_SEGMENT def subtype node lon lat elev — the node id is
            # the encoder's, never ours
            seg = [(toks[1], toks[2]), [float(toks[4]), float(toks[5])], 0,
                   [0.0, 0.0]]
            continue
        if kw == "SHAPE_POINT" and seg is not None:
            seg[2] += 1
            continue
        if kw == "END_SEGMENT" and seg is not None and len(toks) >= 5:
            seg[3] = [float(toks[2]), float(toks[3])]
            # CANONICAL ORIENTATION: the encoder may emit a segment
            # end-first, and both ends of a junction share a coordinate —
            # so a segment is matched on BOTH endpoints, ordered.
            p0 = (seg[1][0], seg[1][1])
            p1 = (seg[3][0], seg[3][1])
            if p1 < p0:
                p0, p1 = p1, p0
            segs.setdefault((seg[0][0], seg[0][1], seg[2]), []).append(
                (p0[0], p0[1], p1[0], p1[1]))
            seg = None
            continue
        if kw == "BEGIN_POLYGON":
            cur = [tuple(toks[1:]) + (filt,), []]
            continue
        if kw == "BEGIN_WINDING" and cur is not None:
            cur[1].append(0)
            continue
        if kw == "POLYGON_POINT" and cur is not None and cur[1]:
            cur[1][-1] += 1
            continue
        if kw == "END_WINDING" and cur is not None:
            continue
        if kw == "END_POLYGON" and cur is not None:
            polys.append((cur[0], tuple(cur[1])))
            cur = None
            continue
        struct.append(toks)
    return struct, places, polys, segs


#: The dump keyword of the elevation scale row (``HEIGHTS quantum base``).
HEIGHTS_KEYWORD = "HEIGHTS"

#: ``HEIGHTS quantum base`` as DSFTool writes it (a trailing
#: ``# max encodeable ...`` comment may follow and is not read — it is
#: ``quantum * POOL_QUANTA + base``, recomputed here).
_HEIGHTS_ROW = re.compile(rf"^{HEIGHTS_KEYWORD}\s+(\S+)\s+(\S+)")


def _heights_keyword_only(struct: list[list[str]]) -> list[list[str]]:
    """``struct`` with every ``HEIGHTS`` row reduced to its KEYWORD, so the
    row's PRESENCE is still compared and its operands are not."""
    return [r[:1] if r and r[0] == HEIGHTS_KEYWORD else r for r in struct]


def _heights_scale(text: str) -> tuple[str, float, float] | None:
    """``(quantum as written, quantum, base)`` of a dump's ``HEIGHTS`` row,
    or ``None`` when the text carries none."""
    for raw in text.splitlines():
        m = _HEIGHTS_ROW.match(raw.strip())
        if m is None:
            continue
        try:
            return m.group(1), float(m.group(1)), float(m.group(2))
        except ValueError:
            return None
    return None


def _encodable_elevations(quantum: float, base: float) -> tuple[float, float]:
    """``(lowest, highest)`` elevation a ``HEIGHTS quantum base`` pool can
    carry: a 16-bit plane stores ``base + quantum * q`` for
    ``0 <= q <= POOL_QUANTA``, which is the ``# max encodeable`` DSFTool
    prints beside the row."""
    return base, base + quantum * POOL_QUANTA


def _heights_reconciled(sa: list[list[str]], sb: list[list[str]],
                        places: dict, expected: str, actual: str
                        ) -> tuple[list[list[str]], list[list[str]], str]:
    """``(expected rows, actual rows, re-pool record)`` — THE ONE SITE that
    decides what the ``HEIGHTS`` row means to the round trip.

    The row is the scale of the ELEVATION plane of the object pools, and
    DSFTool stores it only beside an ``OBJECT_MSL`` / ``OBJECT_AGL`` row.
    Two measurements set the law:

    * #131 (lane roundtrip131, 2026-10-01, Aerosoft KASE ``+39-107.dsf``,
      14 ``OBJECT_MSL`` at 2337-2444 m, ``HEIGHTS 0.06250``): with every
      elevated row converted on-ground, texts carrying ``0.06250``,
      ``0.12500``, ``0.03125`` or NO ``HEIGHTS`` row encode to ONE
      byte-identical DSF, re-dumped as ``0.03125``; a polygon/road-only
      DSF re-dumps ``0.50000`` whatever its text says.  With NO elevated
      row left there is nothing in the DSF to carry the quantum.
    * #181/#166 (this lane, 2026-10-02, DSFTool 2.4.0-b1 on linux): the
      quantum DSFTool PRINTS on ``--dsf2text`` is not a function of the
      DSF.  One binary, one byte-identical 537-byte input (``cmp``
      clean), same invocation: ``/tmp/m1/x.dsf -> /tmp/m1/aa.text`` dumps
      ``HEIGHTS 0.06250  # max encodeable 4095.93750`` and
      ``/tmp/bt181/mA/x.dsf -> /tmp/bt181/mA/aa.text`` dumps
      ``HEIGHTS 1.00000  # max encodeable 65535.00000``, 3/3 each; in ONE
      directory a fresh output path gives ``1.00000`` and overwriting an
      existing one gives ``0.06250``.  ``strace -e trace=openat,write``
      over both: the ONLY difference is one extra
      ``openat(..., O_DIRECTORY)`` of the output path's extra component
      (DSFTool walks the output path) and the resulting ``write`` length
      (845 vs 838 bytes — exactly the 7 by which the two lines differ).
      The input is read identically and nothing else is opened.  The
      ENCODED scale is unaffected: the ``# pool ... p=4`` comments carry
      ``4095.93750`` (= 0.06250 x 65535) in both dumps.  So the printed
      quantum follows DSFTool's own memory, not the file — and the
      Windows ``0.12500`` of #166 is the same field (identical version
      string ``2.4.0-b1``, and it flipped between two runs of one commit).

    Comparing that text IN FULL therefore refuses correct writes at
    random on EVERY platform.  The law is the one both issues name:
    compare the quantum BY ENCODABLE RANGE, not by text.

    1. No elevated placement remains -> nothing stores the quantum:
       compare the KEYWORD only.  A MISSING row is still a structural
       loss (the keyword row disappears and the row lists differ).
    2. An elevated placement remains -> the actual quantum must still
       ENCODE every one of them.  One that does is a PURE RE-POOL:
       accepted, and RECORDED in :attr:`RoundTripReport.heights_repool`.
       One that cannot (KASE's ``0.03125`` tops out at 2047.96875 m, below
       its 2444 m rows — #131's own refusal row) stays a refusal, with
       both texts in the finding.

    Resolution loss needs no separate clause: a quantum change that MOVED
    a row is refused by this same comparison's ``elevation drift``
    finding, exempted ``HEIGHTS`` row or not, since every matched
    placement still has to agree within :data:`TOL_ELEV_M`."""
    elevated = [row[2] for key, rows in places.items()
                if key[0] in CONVERTIBLE_KINDS
                for row in rows if len(row) > 2]
    if not elevated:
        return _heights_keyword_only(sa), _heights_keyword_only(sb), ""
    want, got = _heights_scale(expected), _heights_scale(actual)
    if want is None or got is None or want[0] == got[0]:
        return sa, sb, ""
    low, high = _encodable_elevations(got[1], got[2])
    if any(z < low - TOL_ELEV_M or z > high + TOL_ELEV_M for z in elevated):
        return sa, sb, ""
    return (_heights_keyword_only(sa), _heights_keyword_only(sb),
            f"{want[0]} -> {got[0]}")


def _match(a: list, b: list, tol: float, tiebreak: bool,
           dims: int = 2, tol_heading: float = TOL_HEADING_DEG
           ) -> tuple[int, list]:
    """Greedy nearest-first match of two coordinate-row lists over their
    first ``dims`` columns (indexed on column 0); returns
    ``(unmatched, pairs)``.  ``tiebreak`` separates coincident rows by
    their last column (a heading: two objects may stand on the same
    metre and differ only there); ``dims=4`` matches a road segment on
    BOTH its endpoints, since every junction shares one of them.

    With ``tiebreak`` a candidate INSIDE every tolerance (position,
    elevation, heading) beats a nearer one outside them (#23 sweep,
    EGLL ``+51-001``: two objects 0.5e-6 deg apart, headings 178.8 and
    359.8, trade places under requantisation; nearest-first paired each
    with the other's heading and read a 180 deg drift)."""
    order = sorted(range(len(b)), key=lambda j: b[j][0])
    lons = [b[j][0] for j in order]
    used = [False] * len(b)
    pairs: list = []
    unmatched = 0
    if tiebreak:
        # KLGB +33-119 (9,012 rows of one grass object a few cm apart):
        # nearest-first let an early row take a later row's only fitting
        # counterpart and the chain ended in a 5 m, 107 deg "drift" on an
        # untouched round trip.  Every row that CAN have a counterpart
        # inside every tolerance gets one (a maximum matching); only the
        # rest fall through to nearest-first below.
        cells: dict[tuple[int, int], list[int]] = {}
        for k, o in enumerate(b):
            cells.setdefault((math.floor(o[0] / tol), math.floor(o[1] / tol)),
                             []).append(k)
        fits = []
        for row in a:
            cx, cy = math.floor(row[0] / tol), math.floor(row[1] / tol)
            near = [k for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                    for k in cells.get((cx + dx, cy + dy), ())
                    if _fits(row, b[k], tol, dims, tol_heading)]
            near.sort(key=lambda k, r=row: sum(abs(b[k][i] - r[i])
                                               for i in range(dims)))
            fits.append(near)
        owner = _max_matching(fits, len(b))
        for cand, i in enumerate(owner):
            if i >= 0:
                used[cand] = True
                pairs.append((a[i], b[cand]))
        done = set(owner)
        a = [row for i, row in enumerate(a) if i not in done]
    for row in a:
        j = bisect_left(lons, row[0] - tol)
        best, bd = None, (2, 1e18)
        while j < len(order) and lons[j] <= row[0] + tol:
            cand = order[j]
            if not used[cand]:
                o = b[cand]
                d = sum(abs(o[i] - row[i]) for i in range(dims))
                miss = 0
                if tiebreak:
                    d += 1e-9 * _ang(o[-1], row[-1])
                    miss = 0 if _fits(row, o, tol, dims, tol_heading) else 1
                if (miss, d) < bd:
                    bd, best = (miss, d), cand
            j += 1
        if best is None:
            unmatched += 1
            continue
        used[best] = True
        pairs.append((row, b[best]))
    return unmatched, pairs


def _fits(row: _t.Sequence[float], o: _t.Sequence[float], tol: float,
          dims: int, tol_heading: float) -> bool:
    """Whether ``o`` is ``row``'s counterpart inside every tolerance."""
    return (all(abs(o[i] - row[i]) <= tol for i in range(dims))
            and _ang(o[-1], row[-1]) <= tol_heading
            and (len(row) < 4 or abs(o[2] - row[2]) <= TOL_ELEV_M))


def _max_matching(fits: _t.Sequence[_t.Sequence[int]], n_b: int) -> list[int]:
    """``owner[j]``: the row of ``fits`` matched to candidate ``j`` (``-1``
    for none) — a MAXIMUM matching (augmenting paths, iterative; the
    greedy first pass leaves almost every row done)."""
    owner = [-1] * n_b
    held: dict[int, int] = {}               # row -> its candidate
    for i, cands in enumerate(fits):
        for j in cands:
            if owner[j] < 0:
                owner[j], held[i] = i, j
                break
    for root, cands in enumerate(fits):
        if root in held or not cands:
            continue
        via: dict[int, int] = {}            # candidate -> the row reaching it
        stack, free = [root], -1
        while stack and free < 0:
            i = stack.pop()
            for j in fits[i]:
                if j in via:
                    continue
                via[j] = i
                if owner[j] < 0:
                    free = j
                    break
                stack.append(owner[j])
        j = free
        while j >= 0:                       # flip the path back to root
            i = via[j]
            nxt = held.get(i, -1)
            owner[j], held[i] = i, j
            j = nxt if i != root else -1
    return owner


def _ang(a: float, b: float) -> float:
    d = abs(a - b) % 360.0
    return min(d, 360.0 - d)


#: The dump keyword of the point pools' subdivision (``DIVISIONS n``).
DIVISIONS_KEYWORD = "DIVISIONS"


def _divisions(rows: list[list[str]]) -> int | None:
    for r in rows:
        if r[:1] == [DIVISIONS_KEYWORD] and len(r) > 1:
            try:
                return int(r[1])
            except ValueError:
                return None
    return None


def _divisions_reconciled(sa: list[list[str]], sb: list[list[str]]
                          ) -> tuple[list[list[str]], list[list[str]]]:
    """``(expected rows, actual rows)`` with the ``DIVISIONS`` operand
    dropped when the written file's is NO FINER than the text's.

    ``DIVISIONS n`` in a text is the encoder's CAP on how finely it cuts
    the point pools; the reader does not store the row, it prints the
    finest cut the pools carry, which follows where the geometry lies
    (#2291, DSFTool 2.4.0-b1, 2026-11-26):

    * a copy of TNCM_1_Apt's ``+17-063.dsf`` with its 8 draped photos
      hidden has no pool at all and dumps the default ``DIVISIONS 2``;
    * one 3-point polygon encodes to ONE byte-identical DSF under
      ``DIVISIONS 8``, ``16`` or ``32`` and dumps ``DIVISIONS 8`` each
      time;
    * TNCM's own text encodes identically under 16 and 64, differently
      under 2 -- the cap is real, and an edit that removes or adds
      geometry moves the printed value.

    The geometry the pools carry is compared row by row (placements,
    polygons, segments, inside the tolerances), so a printed cut at or
    below the cap is not a loss.  One ABOVE the cap is not something the
    text could have encoded and stays a refusal, as does a missing row."""
    want, got = _divisions(sa), _divisions(sb)
    if want is None or got is None or got > want:
        return sa, sb

    def keyword_only(rows: list[list[str]]) -> list[list[str]]:
        return [r[:1] if r[:1] == [DIVISIONS_KEYWORD] else r for r in rows]
    return keyword_only(sa), keyword_only(sb)


def compare_dumps(expected: str, actual: str) -> RoundTripReport:
    """The pinned comparison of two dump texts (the module docstring's
    rules).  Order-insensitive wherever the encoder reorders."""
    findings: list[str] = []
    sa, pa, ga, na = _split_rows(expected)
    sb, pb, gb, nb = _split_rows(actual)
    sa, sb, heights_repool = _heights_reconciled(sa, sb, pa, expected, actual)
    sa, sb = _divisions_reconciled(sa, sb)
    # the first row is DSFTool's line-ending mark of the machine that
    # dumped it ('A' on macOS, 'I' on Linux/Windows), not content
    if sa[:1] and sb[:1] and sa[0] in (["A"], ["I"]) and sb[0] in (["A"], ["I"]):
        sb = [sa[0]] + sb[1:]
    # #60: the tolerances follow the pools of BOTH texts (the encoder
    # re-pools), floored at the pinned values
    tol_deg, tol_heading = pool_tolerances(expected, actual)

    if len(sa) != len(sb):
        findings.append(f"structural rows {len(sa)} -> {len(sb)}")
    for k, (x, y) in enumerate(zip(sa, sb)):
        if x != y:
            findings.append(f"structural row {k}: {' '.join(x)!r} -> {' '.join(y)!r}")
            break

    if sorted(ga) != sorted(gb):
        findings.append(f"polygon shapes differ ({len(ga)} -> {len(gb)})")

    total = unmatched = 0
    md = mh = mz = 0.0
    for key in sorted(set(pa) | set(pb)):
        a = pa.get(key, [])
        b = list(pb.get(key, []))
        total += len(a)
        if len(a) != len(b):
            findings.append(f"{key[0]} def {key[1]} (filter {key[2]}): "
                            f"{len(a)} -> {len(b)} placements")
        u, pairs = _match(a, b, tol_deg, True, tol_heading=tol_heading)
        unmatched += u
        has_z = key[0] in CONVERTIBLE_KINDS
        for row, o in pairs:
            md = max(md, abs(o[0] - row[0]), abs(o[1] - row[1]))
            mh = max(mh, _ang(o[-1], row[-1]))
            if has_z and len(o) > 2 and len(row) > 2:
                mz = max(mz, abs(o[2] - row[2]))
    if unmatched:
        findings.append(f"{unmatched} placement(s) with no counterpart within "
                        f"{tol_deg:.3g} deg")

    seg_unmatched = 0
    for key in sorted(set(na) | set(nb)):
        a = na.get(key, [])
        b = list(nb.get(key, []))
        if len(a) != len(b):
            findings.append(f"network {key}: {len(a)} -> {len(b)} segments")
        u, pairs = _match(a, b, tol_deg, False, dims=4)
        seg_unmatched += u
        for row, o in pairs:
            md = max(md, max(abs(o[i] - row[i]) for i in range(4)))
    if seg_unmatched:
        findings.append(f"{seg_unmatched} road segment(s) with no counterpart "
                        f"within {tol_deg:.3g} deg")

    if md > tol_deg:
        findings.append(f"position drift {md:.3g} deg > {tol_deg:.3g}")
    if mh > tol_heading:
        findings.append(f"heading drift {mh:.4g} deg > {tol_heading:.4g}")
    if mz > TOL_ELEV_M:
        findings.append(f"elevation drift {mz:.4g} m > {TOL_ELEV_M}")
    return RoundTripReport(not findings, total, unmatched + seg_unmatched, md, mh, mz,
                           tuple(findings), heights_repool)


def verify_roundtrip(dsf_path: str, expected_text: str, tool: str,
                     text_out: str | None = None) -> RoundTripReport:
    """Dump ``dsf_path`` again and compare it with the edited text."""
    tmp = text_out
    if tmp is None:
        fd, tmp = tempfile.mkstemp(suffix=".verify.text")
        os.close(fd)
    dump(dsf_path, tmp, tool)
    with open(tmp, "r", encoding="utf-8", errors="replace") as fh:
        actual = fh.read()
    if text_out is None:
        os.unlink(tmp)
    return compare_dumps(expected_text, actual)


# ── the write ───────────────────────────────────────────────────────────

@_dc.dataclass(frozen=True)
class WriteResult:
    dsf_path: str
    backup_path: str
    backup_created: bool
    dump_text_path: str
    provenance_path: str
    report: RoundTripReport
    counts: _t.Mapping[str, int]
    #: §12a: the row the classifier read, and what the write had to do
    #: about it — ``""`` on the normal path (D3 / D4).
    state: str = ""
    superseded_path: str = ""
    preserved_path: str = ""
    notes: tuple[str, ...] = ()
    #: #25: the SIBLING airports whose recorded edits of this same DSF
    #: were re-applied beside this plan's, and the body files of theirs
    #: this write orphaned (a stale record, or an ordinal this plan now
    #: claims) and removed.
    composed_airports: tuple[str, ...] = ()
    orphaned_bodies: tuple[str, ...] = ()
    #: #433: what the accepted missing-art omission removed
    #: (``pack_art.omit_definitions``'s counts); empty when none was asked
    omitted: _t.Mapping[str, int] = _dc.field(default_factory=dict)
    #: #678: the definitions the edit left with no row, dropped
    #: (``pack_art.omit_definitions``'s counts: ``{"object_defs": n}``)
    unused_dropped: _t.Mapping[str, int] = _dc.field(default_factory=dict)
    #: #1246: the plan as written — a split DSFTool could not place is
    #: undone there (its placement ``Kept``, written whole)
    plan: PlacementPlan | None = None
    #: #1703: the rows written at a hand-set seat (``user_seats``)
    hand_seated: tuple[int, ...] = ()
    #: #1884 round 2 B1: the GUEST rows of another tile's build
    #: (``LOWS@+47+012``) that could not be re-applied (stale or garbled)
    #: and were dropped; :func:`write_pack` took each one's home DSF back
    stale_guests: tuple[str, ...] = ()


def _sibling_plans(entry: _t.Mapping, plan: PlacementPlan, text: str,
                   backup_sha: str, drop: _t.Collection[str] = (),
                   notes: list[str] | None = None,
                   stale: list[str] | None = None
                   ) -> tuple[list[PlacementPlan], dict[str, dict]]:
    """#25: the OTHER airports' recorded edits of this DSF, as plans to
    compose, plus their record rows to carry forward.

    A sibling is re-applied only when its edits were built against THIS
    pristine dump (``dsf_dump_key.row_is_current``: the dump keyed with
    its HEIGHTS row and ``# file:`` path excluded, #1584/#1799; a row
    from before that key is re-keyed here) and parse; a stale or garbled row is dropped — with a
    note — and its bodies become orphans the write removes.  So is
    every airport named in ``drop`` (RULINGS 2026-10-12d: an airport left
    without a patch is no longer seated).  A GUEST key (``LOWS@+47+012``,
    #1884) is a row of its own — another tile's build wrote it — and is
    dropped only by its own name; one that cannot be re-applied is also
    added to ``stale`` (:func:`write_pack` takes its home DSF back).
    Sorted by ICAO so the composition is deterministic."""
    airports = entry.get("airports")
    if not isinstance(airports, dict):
        return [], {}
    key, printed = _dk.dump_key(text), _dk.printed_sha(text)
    path_key = _dk.path_dump_key(text)
    plans: list[PlacementPlan] = []
    keep: dict[str, dict] = {}
    for icao in sorted(airports):
        if icao == plan.icao or icao in drop:
            continue
        guest = _dsf.owner_of(icao) != icao
        row = airports.get(icao)
        if not isinstance(row, dict) or not _dk.row_is_current(
                row, entry, key, printed, backup_sha, path_key):
            if notes is not None:
                notes.append(f"{icao}: its recorded edits were built against "
                             f"another version of this DSF and were not "
                             f"re-applied")
            if guest and stale is not None:
                stale.append(icao)
            continue
        try:
            sib = PlacementPlan.from_dict({
                **dict(row.get("edits") or {}),
                "icao": icao, "pack_name": plan.pack_name,
                "pack_root": plan.pack_root, "dsf_path": plan.dsf_path,
                "dsf_backup_path": plan.dsf_backup_path})
        except (KeyError, ValueError, TypeError):
            if guest and stale is not None:
                stale.append(icao)
            continue
        plans.append(sib)
        keep[icao] = {**row, _dk.KEY_FIELD: key}
    return plans, keep


def missing_body_files(pack_root: str, plan: _t.Any) -> list[str]:
    """Every ``new_resource`` the plan writes an ``OBJECT_DEF`` for that is
    not a file in the pack — the DSF would reference art nothing wrote
    (#1214 round 3, R1: the owner's 1.0.417 LFPG and KMCI DSFs named 21)."""
    facades = getattr(plan, "new_facades", tuple)()           # #2042
    facades = tuple(facades) + tuple(getattr(plan, "new_agps", tuple)())  # #2090
    return [r for r in tuple(plan.new_resources()) + tuple(facades)
            if not os.path.isfile(os.path.join(pack_root, *r.replace("\\", "/").split("/")))]


def _refuse_missing_bodies(pack_root: str, plan: _t.Any) -> None:
    missing = missing_body_files(pack_root, plan)
    if missing:
        raise ValueError(
            f"REFUSING to write a DSF naming {len(missing)} body file(s) that do "
            f"not exist in the pack (#1214 R1): {missing[:4]}")


def write_pack(pack_root: str, plan: PlacementPlan, tool: str, *,
               work_dir: str | None = None, **kw: _t.Any) -> WriteResult:
    """Apply ``plan`` to the pack's DSF — :func:`_write_pack` (every
    keyword is its).  Without ``work_dir`` the dumps and the encode go in
    a temp folder that is REMOVED afterwards, written or not: it held two
    full dumps of the pack per write and was never removed (3,321 of
    them, 10 GB, on the owner's drive on 2026-11-04)."""
    if work_dir:
        return _guests_home(pack_root, _write_pack(
            pack_root, plan, tool, work_dir=work_dir, **kw), tool, kw)
    work = tempfile.mkdtemp(prefix="o4_dsf_write_")
    try:
        result = _write_pack(pack_root, plan, tool, work_dir=work, **kw)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return _guests_home(pack_root, result, tool, kw)


def _guests_home(pack_root: str, result: WriteResult, tool: str,
                 kw: _t.Mapping[str, _t.Any]) -> WriteResult:
    """#1884 round 2 B1: a guest row this write could not re-apply
    (``WriteResult.stale_guests``) left its placements drawn by NEITHER
    tile — its home DSF names them routed away.  In the same write that
    home DSF goes back to its original for that airport
    (``unpatched_pack.restore_stale_guests``: rigid as authored, never
    missing), said at verbosity 0."""
    if not result.stale_guests:
        return result
    from . import unpatched_pack as _up  # lazy: it reads this module
    _up.restore_stale_guests(
        pack_root, result.stale_guests, tool,
        allow_live_install=bool(kw.get("allow_live_install", False)),
        engine_version=str(kw.get("engine_version", "") or ""))
    return result


def _with_overlap_hides(pack_root: str, dsf_path: str,
                        gen_recipe: _t.Mapping[str, _t.Any]) -> _t.Mapping[str, _t.Any]:
    """#2145: the generated recipe with the rows the user's pack-priority
    answers hide in THIS DSF (``pack_overlap_choice.overlap_hides``, read
    on every write, never recorded: Undo is the answer changing)."""
    from . import pack_overlap_choice as _ovc  # lazy: it reads the stores
    hides = _ovc.overlap_hides(pack_root, dsf_path)
    if not hides:
        return gen_recipe
    return dict(gen_recipe or {}, overlap_hides=[tuple(h) for h in hides])


def _with_road_cover(pack_root: str, dsf_path: str,
                     gen_recipe: _t.Mapping[str, _t.Any]) -> _t.Mapping[str, _t.Any]:
    """RULINGS 2026-11-19i (owner 2026-11-19T01:35Z "Yes, skip our overlay
    roads where simheaven covers"): the recipe with ``drop_network`` when
    this is one of OUR overlay packs (``O4_Overlay_Pack.is_ours``) and an
    enabled pack replaces the default road network over the tile
    (``O4_Overlay_Pack.road_cover``); its forests and buildings stay.  Read
    on every write, never recorded: the roads are back on the first write
    after that pack is gone."""
    import O4_Overlay_Pack as _OP  # lazy: the engine's install reading
    import O4_UI_Utils as UI

    from .tile_route import tile_of_dsf
    tile = tile_of_dsf(dsf_path)
    if tile is None or not _OP.is_ours(pack_root):
        return gen_recipe
    cover = _OP.road_cover(os.path.dirname(os.path.normpath(pack_root)), *tile)
    if cover is None:
        return gen_recipe
    UI.vprint(0, f"   {tile[0]:+03d}{tile[1]:+04d}: our overlay leaves its road network "
                 f"out -- {cover[0]} {cover[1]}.")
    return dict(gen_recipe or {}, drop_network=cover[0])


def _write_pack(pack_root: str, plan: PlacementPlan, tool: str, *,
               allow_live_install: bool = False,
               work_dir: str | None = None,
               engine_version: str = "",
               law_digest: str = "",
               body_files: _t.Sequence[str] = (),
               omit: _t.Sequence[_pa.MissingDef] = (),
               drop: _t.Collection[str] = (),
               forests: _t.Mapping[str, str] | None = None,
               seats: _us.ByAirport | None = None,
               optimise: _t.Mapping[str, _t.Any] | None = None,
               drapes: _t.Sequence[_pa.MissingDef] | None = None,
               gen_recipe: _t.Mapping[str, _t.Any] | None = None,
               mend: bool = True) -> WriteResult:
    """Apply ``plan`` to the pack's DSF (§3.3-§3.5).

    The pristine DSF is kept ONCE as ``<name>.dsf.anchor_bak`` and is
    the source of the dump every time, so a rerun of the same plan
    produces the same bytes and two different plans never stack.  The
    edited text is encoded to a temp DSF, VERIFIED, and only then moved
    into place; ``o4_placement_provenance.json`` lands beside it.

    ``allow_live_install`` is the lane-safety switch of §3.5: without it
    a pack under a live X-Plane install is REFUSED.

    ``omit`` (owner RULINGS 2026-10-06c, #433) is the missing art the
    USER ACCEPTED to build without: the edited text loses those
    definitions and every row that uses one (``pack_art.omit_definitions``,
    applied AFTER the plan's edits, whose ordinals count the pristine
    rows), and the record gains ``omitted_art``.  The backup is the
    pristine file as always, so a later write without ``omit`` puts them
    back.  A plan with no ICAO is the omission alone: every recorded
    airport's edits are re-applied and none is re-recorded.

    ``drop`` (owner RULINGS 2026-10-12d) names recorded airports whose
    edits are NOT re-applied: their rows leave the record and their
    bodies go as orphans.  With a plan with no ICAO that is "this DSF
    without that airport's seating, the others' kept"
    (``unpatched_pack.restore_airport``).

    ``forests`` (issues #1360, #1710) is the X-Plane 12 3D tree upgrade the
    user accepted, ``{declared path: target}`` (``pack_forests.
    apply_upgrade``, applied last).  ``None`` keeps the one the
    record holds for this pristine DSF, so a placement write never drops
    it; ``{}`` writes the DSF without it (the user's Undo).  The record
    gains ``forest_upgrade``.

    ``seats`` (issue #1703) is the objects the user seated by hand,
    ``{ICAO: {row: UserSeat}}`` for the airports this write sets
    (``{ICAO: {}}`` clears one); every other airport keeps what the record
    holds for this pristine DSF, and ``drop`` drops its seats too.  They
    are applied over the composed edits (``user_seats.apply``: only their
    rows change) and are NOT part of any airport's recorded edits, so a
    row whose seat is cleared gets its placement back; the record gains
    ``user_seats``.

    ``optimise`` (issue #1707) is the "Optimise pack" recipe the user
    accepted (``pack_optimise``): its duplicate placements leave the dump
    with the plan's own §15 (4) drops, before the omission.  ``None``
    re-applies the recipe the record holds for this pristine DSF, ``{}``
    writes without it (Undo).  The record gains ``pack_optimise``.

    ``drapes`` (issue #1916) is the pack's draped orthophotos the user
    chose to hide (``pack_drapes.draped_orthos``): their definitions and
    every polygon drawing one leave the dump with the omission.  ``None``
    keeps the hiding the record holds for this pristine DSF, ``()``
    writes without it (Undo).  The record gains ``hidden_drapes``.

    ``gen_recipe`` (spec 2123, RULINGS 2026-11-16y) is the recipe of the
    airport's GENERATED decks and road bridges (``generated_pack.recipe``):
    its pages clipped, its objects placed and its road chains added after
    every other edit, its files written into the pack.  ``None`` keeps the
    recipe the record holds for this pristine DSF; ``{}`` writes without
    it.  The record gains ``o4_generated``.

    THE PACK HEALTH CHECK (issue #1978, ``pack_health``) runs on every
    write, with no keyword: the vendor defects it knows (duplicate and
    stacked line placements, malformed light records in the pack's
    objects) are repaired in the written DSF and its copies of those
    objects.  The record gains ``pack_health``."""
    dsf_path = plan.dsf_path or ""
    if not os.path.isfile(dsf_path):
        raise FileNotFoundError(f"DSF not found: {dsf_path!r}")
    if not os.path.abspath(dsf_path).startswith(os.path.abspath(pack_root) + os.sep):
        raise ValueError(f"DSF {dsf_path!r} is not inside pack root {pack_root!r}")
    if live_install_roots(dsf_path) and not allow_live_install:
        raise PermissionError(
            f"REFUSING to write a live X-Plane installation: {dsf_path!r} "
            f"(spec §3.5 — a lane writes a COPY of the pack; the app's driver "
            f"passes allow_live_install=True)")

    # a TORN pack (its DSF names bodies that are gone) goes back on its
    # original first: no write may compose a row whose art is missing.
    # ``mend=False`` is ``placement_write.apply_plan``, which mended
    # BEFORE its restore: mid-write the record still names the previous
    # bodies the restore removed, and reading that as torn removed the
    # new bodies of the same names (1.0.468, nearly every airport)
    mended = None
    if mend:
        # lazy: torn_pack reads this module
        from . import torn_pack as _tp
        mended = _tp.repair(pack_root, dsf_path)

    # ── §12a: IS THE BACKUP STILL THE PACK'S? ───────────────────────────
    verdict = _bs.classify_dsf(dsf_path)
    if not verdict.may_write:
        raise BackupUnproven(_stand_down_line(verdict))
    notes: list[str] = [mended.line()] if mended else []
    superseded = preserved = ""
    if verdict.state is State.REPLACED:
        # D5: THE USER'S NEW FILE.  Retire the old backup under a stamped
        # name (never delete, never overwrite a previous one) and adopt
        # the live file as the new original.
        superseded = _bs.adopt(verdict)
        notes.append(f"adopted the installed {os.path.basename(dsf_path)} as "
                     f"the new original; the previous backup was kept as "
                     f"{os.path.basename(superseded)}")
    elif verdict.state is State.UNPROVEN:
        # D6 under OWNER Q2 (RULINGS 2026-09-18l): ownership cannot be
        # proven, so ASSUME the file is ours — but keep its bytes first.
        preserved = _bs.preserve_live_copy(verdict)
        notes.append(
            f"could not tell whether {os.path.basename(dsf_path)} is this "
            f"app's own rewrite or a new version you installed; a copy of "
            f"the installed file was kept as {os.path.basename(preserved)} "
            f"and the DSF was rebuilt from its backup")
    elif verdict.state is State.OURS and not _bs.backup_matches_record(dsf_path):
        notes.append(f"the backup {os.path.basename(verdict.backup or '')} no "
                     f"longer matches what this app recorded — building from "
                     f"it and re-recording")

    backup = plan.dsf_backup_path or (dsf_path + BACKUP_SUFFIX)
    created = False
    if not os.path.isfile(backup):
        shutil.copy2(dsf_path, backup)
        created = True
        _bs.invalidate_memo()

    work = work_dir or tempfile.mkdtemp(prefix="o4_dsf_write_")
    os.makedirs(work, exist_ok=True)
    base = os.path.basename(dsf_path)
    pristine_text = os.path.join(work, base + ".pristine.text")
    edited_text = os.path.join(work, base + ".edited.text")
    out_dsf = os.path.join(work, base + ".new")

    dump(backup, pristine_text, tool)
    # THE DUMP ROUND-TRIPS BYTE-EXACTLY, ON EVERY PLATFORM (lane xplatcrlf,
    # 2026-09-17).  Both sides pin the same codec AND the same terminator:
    #   - utf-8/surrogateescape: X-Plane resource paths are UTF-8, and a
    #     byte that is not decodes and re-encodes to ITSELF, so a line
    #     ``edit_dump`` does not touch is handed back to DSFTool unchanged
    #     whatever the machine's locale encoding happens to be.
    #   - newline="\n": the universal-newline read already normalises the
    #     dump to "\n" before ``edit_dump`` splits it with keepends, so the
    #     unqualified text-mode write was re-expanding that to CRLF on
    #     Windows and nowhere else.
    with open(pristine_text, "r", encoding="utf-8",
              errors="surrogateescape") as fh:
        text = fh.read()
    # ── #25: THE OTHER AIRPORTS SERVED BY THIS DSF ──────────────────────
    # The dump is always the PRISTINE one, so a plan carrying only this
    # airport's edits erased the sibling's rows (TNCM + TFFG, one DSF)
    # and the restore step then removed its bodies.  Their recorded edit
    # sets are re-applied beside this plan's, this plan winning every
    # ordinal it claims; a sibling body no longer named by the composed
    # edit is an orphan and goes after the move.
    dump_sha = _dk.printed_sha(text)
    # The printed HEIGHTS row follows DSFTool's memory, not the file
    # (``dsf_heights``); the encode builds the elevation pools from it, so
    # the edit starts from the row the FILE gives — a rerun of one plan
    # writes the same bytes.  The sibling records (#25) key the dump with
    # that row excluded (``dsf_dump_key``, #1584).
    pinned = _dh.pin_heights(text)
    prior_entry = _bs.dsf_entry(_bs.read_record(dsf_path), base)
    backup_sha = sha256_file(backup)
    # a re-applied record keeps the rules it was written under; only a
    # recompute (``forests=`` given) is stamped current (#1920)
    forests_version = None
    if forests is None:
        forests = _pf.recorded(prior_entry, backup_sha)
        forests_version = _pf.recorded_version(prior_entry)
    hand = _us.merged(_us.recorded(prior_entry, backup_sha), seats, drop)
    rows = _us.placements(pristine_text) if hand else ()
    if optimise is None:
        optimise = _po.recorded(prior_entry, backup_sha)
    if drapes is None:
        drapes = _pd.recorded(prior_entry, backup_sha)
    if gen_recipe is None:
        gen_recipe = _gen.recorded(prior_entry, backup_sha)
    gen_recipe = _with_road_cover(pack_root, dsf_path,
                                  _with_overlap_hides(pack_root, dsf_path, gen_recipe))
    _gen.write_files(pack_root, gen_recipe)
    gen_counts: dict = {}
    # one omission: the missing art the user accepted and the photos hidden
    gone = {(m.kind, m.index) for m in omit}
    omit_all = tuple(omit) + tuple(m for m in drapes
                                   if (m.kind, m.index) not in gone)
    generated = _po.write_generated(pack_root, optimise) if optimise else []
    stale_guests: list[str] = []
    siblings, sibling_rows = _sibling_plans(prior_entry, plan, text,
                                            backup_sha, drop, notes,
                                            stale_guests)
    # #1246: a split DSFTool cannot place (a body off the tile) is undone
    # — the placement is written whole — and never fails the pack.
    undone: dict[int, str] = dict.fromkeys(
        _sg.off_tile_splits(plan, _sg.tile_box(text)), "a body falls off the tile")
    asked = set(plan.new_resources())
    while True:
        plan = _sg.without_splits(plan, undone, "split undone: " + "; ".join(
            sorted(set(undone.values()))))
        composed = plan.compose(siblings)
        placed, seated, refused = _us.apply(composed, _us.union(hand), rows)
        _refuse_missing_bodies(pack_root, placed)            # #1214 R1
        edited, omitted, unused, optimised, swapped, health, fixed = \
            _edited_text(pinned, placed, omit_all,
                         engine_version or plan.provenance.engine_version,
                         optimise, pack_root)
        edited, renamed = _pf.apply_upgrade(edited, pinned, forests, pack_root)
        # spec 2123: the generated decks and road bridges, last
        edited, gen_counts = _gen.apply_text(edited, gen_recipe, splits=composed.splits,
                                             pack_root=pack_root)
        # #2178: an object row off the tile never reaches the encoder
        edited, off_tile = _gt.drop_off_tile_objects(edited, _sg.tile_box(edited))
        # a seat under the pinned HEIGHTS base cannot be encoded
        edited = _dh.cover_row_elevations(edited)
        # ... and a seat is stored at its nearest quantum, never floored
        edited = _dh.nearest_row_elevations(edited)
        # a row DSFTool would refuse fails the whole file: named here, never encoded
        refused_rows = _dh.refused_rows(edited)
        if refused_rows:
            raise ValueError(f"{len(refused_rows)} object row(s) the encoder "
                             f"cannot place, first {refused_rows[0]}")
        with open(edited_text, "w", encoding="utf-8",
                  errors="surrogateescape", newline="\n") as fh:
            fh.write(edited)
        try:
            encode(edited_text, out_dsf, tool)
            break
        except (DsfToolError, RuntimeError) as exc:
            pt = _sg.refused_point(str(exc))
            idx = _sg.split_at(plan, *pt) if pt else None
            if idx is None:
                raise
            undone[idx] = "DSFTool could not place a body"
    _undone_notes(plan, undone, notes)
    if off_tile:
        notes.append(f"{off_tile} object row(s) outside the tile {base} covers were "
                     f"left out of it (#2178)")
    if gen_counts.get("hides_drawn"):
        # RULINGS 2026-11-20a (1): a hidden pack bridge still drawn in the
        # written pack is the census's ``pack_bridge_under_deck`` defect
        notes.append(f"DEFECT -- {len(gen_counts['hides_drawn'])} row(s) of hidden pack "
                     f"placement(s) still drawn in {base}: "
                     + ", ".join(sorted({str(r[0]) for r in gen_counts["hides_drawn"]})))
    notes.extend(f"a hand-set object elevation was not applied: {why}; set it "
                 f"again in the patch editor" for why in refused)
    report = verify_roundtrip(out_dsf, edited, tool)
    if not report.ok:
        raise RuntimeError("DSF round-trip verification failed: "
                           + "; ".join(report.findings[:4]))

    counts = dict(placed.counts())
    own_bodies = sorted(
        os.path.relpath(os.path.abspath(f), os.path.abspath(pack_root)
                        ).replace(os.sep, "/")
        for f in body_files)
    # #1703: a split a hand-set seat stands over keeps its bodies — the
    # record still names them, and clearing the seat writes them again
    live_res = set(composed.new_resources()) | set(composed.new_facades()) \
        | set(composed.new_agps())
    undone_res = asked - set(plan.new_resources())       # #1246
    orphaned: list[str] = [b for b in own_bodies if b in undone_res]
    own_bodies = [b for b in own_bodies if b not in undone_res]
    # #25: the record keeps ONE row per airport — its compact edit set
    # (what ``edit_dump`` reads), its bodies and the dump it was built
    # against.  A sibling's bodies survive only where the composed edit
    # still names them; the rest (and every body of a sibling row that
    # was dropped as stale) are orphans.
    airports: dict[str, dict] = {}
    for icao, row in sibling_rows.items():
        names = [b for b in (row.get("body_files") or []) if isinstance(b, str)]
        kept_b = [b for b in names if b.replace("\\", "/") in live_res]
        orphaned.extend(b for b in names if b not in kept_b)
        airports[icao] = {**row, "body_files": sorted(kept_b)}
    old_airports = prior_entry.get("airports")
    if isinstance(old_airports, dict):
        for icao, row in old_airports.items():
            if icao != plan.icao and icao not in airports and isinstance(row, dict):
                orphaned.extend(b for b in (row.get("body_files") or [])
                                if isinstance(b, str))
    if plan.icao:
        airports[plan.icao] = {
            "edits": plan.edit_rows(),
            "body_files": own_bodies,
            "dump_sha256": dump_sha,
            _dk.KEY_FIELD: _dk.dump_key(text),
            "engine_version": engine_version or plan.provenance.engine_version,
            "time": _bs.stamp(),
            # #2129: a guest row's ground (``tile_route.guest_mark``)
            **({"ground": plan.ground} if getattr(plan, "ground", "") else {}),
        }
    orphaned = sorted(set(orphaned) - set(own_bodies))
    bodies = sorted({b for a in airports.values() for b in a["body_files"]})
    bak_stat = os.stat(backup)
    prior = _bs.dsf_entry(_bs.read_record(dsf_path), base).get("written_sha256")
    adopted_rows = list(
        _bs.dsf_entry(_bs.read_record(dsf_path), base).get("adopted") or [])
    if superseded or preserved:
        adopted_rows.append({
            "time": _bs.stamp(),
            "state": verdict.state.value,
            "superseded": os.path.basename(superseded) if superseded else "",
            "preserved": os.path.basename(preserved) if preserved else "",
            "backup_sha256": sha256_file(backup),
            "live_sha256": sha256_file(dsf_path),
        })

    # THE RECORD GOES FIRST (§12a (2)).  It used to be written AFTER the
    # move and non-atomically: a crash between the two left a live file
    # that IS ours beside a record that says it is not, and any three-way
    # rule then reads our own output as "the user's new file" and adopts
    # it.  Written first with the hash of what we are ABOUT to move into
    # place (stat fields null), then again with the live file's stat, the
    # crash window leaves L equal to ``written`` or ``prior_written``, or
    # carrying the mark: row D4, never D5.
    entry = {
        "backup": os.path.basename(backup),
        "backup_sha256": backup_sha,
        "backup_size": bak_stat.st_size,
        "backup_mtime_ns": bak_stat.st_mtime_ns,
        "dump_sha256": dump_sha,
        _dk.KEY_FIELD: _dk.dump_key(text),               # #1799
        "written_sha256": sha256_file(out_dsf),
        "prior_written_sha256": prior,
        "written_size": None,
        "written_mtime_ns": None,
        "body_files": bodies,
        "airports": airports,
        "adopted": adopted_rows,
        "counts": counts,
        "roundtrip": report.to_dict(),
        # #433: the omission the user accepted, or None — never a stale one
        "omitted_art": (_pa.record(sha256_file(backup), omit, omitted,
                                   _bs.stamp()) if omit else None),
        # #1360: the 3D forest upgrade the user accepted, or None
        _pf.RECORD_KEY: (_pf.record(backup_sha, forests, renamed, _bs.stamp(),
                                    version=forests_version)
                         if forests else None),
        # #1703: the objects the user seated by hand, or None
        _us.RECORD_KEY: (_us.record(backup_sha, hand, seated, _bs.stamp())
                         if hand else None),
        # #1916: the pack's draped photos the user chose to hide, or None
        _pd.RECORD_KEY: (_pa.record(backup_sha, drapes, omitted, _bs.stamp())
                         if drapes else None),
        # #1978: the vendor defects the pack health check repaired, or None
        _ph.RECORD_KEY: _ph.record(backup_sha, health, fixed, _bs.stamp()),
        # #1707: the "Optimise pack" recipe the user accepted, or None
        _po.RECORD_KEY: (_po.record(backup_sha, optimise, optimised,
                                    _bs.stamp(), {"swaps": swapped,
                                                  "generated": generated})
                         if optimise else None),
        # #678: the definitions the edit emptied and the write dropped
        "unused_defs_dropped": int(unused.get("object_defs", 0)),
        # spec 2123: the generated decks / road bridges written, or None
        _gen.RECORD_KEY: (_gen.record(backup_sha, gen_recipe, gen_counts, _bs.stamp())
                          if gen_recipe and (gen_recipe.get("decks") or gen_recipe.get("chains")
                                             or gen_recipe.get("regions")) else None),
    }
    # the top-level keys of the LAST write stay exactly as they were
    # (tools and ``v2_rebake_replay.py disk`` read them)
    top = {
        "icao": plan.icao or _bs.read_record(dsf_path).get("icao") or "",
        "pack_name": plan.pack_name,
        "dsf": base,
        "backup": entry["backup"],
        "dump_sha256": entry["dump_sha256"],
        "backup_sha256": entry["backup_sha256"],
        "written_sha256": entry["written_sha256"],
        "engine_version": engine_version or plan.provenance.engine_version,
        "law_digest": law_digest or plan.provenance.law_digest,
        "counts": counts,
        "roundtrip": report.to_dict(),
        "body_files": bodies,
    }
    prov_path = _bs.update_dsf_entry(dsf_path, entry, top_level=top)

    shutil.move(out_dsf, dsf_path)
    _bs.invalidate_memo()

    st = os.stat(dsf_path)
    prov_path = _bs.update_dsf_entry(
        dsf_path, {"written_size": st.st_size,
                   "written_mtime_ns": st.st_mtime_ns})
    # #25: the sibling bodies the composed DSF no longer references go
    # AFTER the move (the live DSF never names a missing file), under
    # 11m's own CUT_MARK guard.
    removed = remove_cut_files(_body_paths(pack_root, orphaned))
    # #1978: a repaired copy the new write no longer names (the vendor
    # fixed the object) goes the same way
    _ph.objects.remove(pack_root, set(_ph.generated_of(prior_entry)) - set(fixed))
    # spec 2123: a generated deck this write no longer places goes too
    _gen.remove(pack_root, set(_gen.files_of(prior_entry))
                - set(_gen.files_of({_gen.RECORD_KEY: entry.get(_gen.RECORD_KEY)})))

    return WriteResult(dsf_path, backup, created, edited_text, prov_path,
                       report, counts, verdict.state.value,
                       superseded, preserved, tuple(notes),
                       tuple(sorted(sibling_rows)), removed, omitted,
                       dict(unused), plan, seated, tuple(stale_guests))


def _edited_text(text: str, composed: PlacementPlan, omit: _t.Sequence,
                 engine_version: str, optimise: _t.Mapping[str, _t.Any],
                 pack_root: str
                 ) -> tuple[str, dict, dict, dict, dict, "_ph.Health", list]:
    """The pristine dump edited by ``composed`` and the optimise recipe's
    duplicate drops (#1707; a duplicate the plan edits keeps its edit),
    the pack health check's duplicate and stacked line placements
    (#1978), the accepted omission (#433) and the dropped unused
    definitions (#678): a definition the edit left with no row (a split's
    original) is not declared; one the AUTHOR declared unused is the
    pack's own and stays.  Then the recipe's library swaps (#1707 D2)
    move the rows still drawing a swapped object — a split body of one
    stays the pack's — and last the rows still naming a vendor object
    with a malformed light name our repaired copy (#1978; the copies
    written are returned)."""
    edited_rows = ({c.index for c in composed.conversions}
                   | {s.placement.index for s in composed.splits}
                   | {m.index for m in getattr(composed, "msl_seats", ())})
    also_drop, optimised = _po.drop_ordinals(
        text.splitlines(keepends=True), optimise, edited_rows)
    edited = edit_dump(text, composed, engine_version, also_drop,
                       pack_root=pack_root)
    edited, polys = _ph.repair_polygons(edited)
    omitted: dict[str, int] = {}
    if omit:
        edited, omitted = _pa.omit_definitions(edited, omit)
    edited, unused = _pa.omit_definitions(edited, _pa.unused_definitions(
        edited, keep={m.path for m in _pa.unused_definitions(text)}))
    edited, swapped = _po.apply_rows(edited, optimise)
    edited, lights, fixed = _ph.repair_objects(edited, pack_root)
    return (edited, omitted, unused, optimised, swapped,
            _ph.Health(polys, lights), fixed)


def _undone_notes(plan: PlacementPlan, undone: _t.Mapping[int, str],
                  notes: list[str]) -> None:
    """#1246 (c): one note per undone split — printed at verbosity 0."""
    res = {k.index: k.resource for k in plan.kept}
    for idx, why in sorted(undone.items()):
        notes.append(f"{plan.icao or 'airport'}: {res.get(idx, '?')} "
                     f"(placement {idx}) written whole, not split — {why}")


def _stand_down_line(v) -> str:
    """§12a (4): the ONE line the user sees when the write half stands
    down for a DSF.  Rows D2 and D8 only — under the owner's Q2 answer
    (RULINGS 2026-09-18l) row D6 no longer stands down."""
    name = os.path.basename(v.live)
    if v.state is State.ORIGINAL_LOST:
        return (f"the original of {name} is missing and the installed file is "
                f"this app's own rewrite. Reinstall the pack.")
    return (f"cannot read the backup of {name} "
            f"({os.path.basename(v.backup)}), so nothing in the pack was "
            f"changed and its objects were not re-seated. To continue, "
            f"reinstall the pack (or delete {os.path.basename(v.backup)} if "
            f"the installed file is the one you want).")
