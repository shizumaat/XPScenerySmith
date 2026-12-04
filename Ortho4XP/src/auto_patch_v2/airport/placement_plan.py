"""THE PLACEMENT PLAN'S SPLIT HALF (spec ``object-placement-spec.md`` §2
``splits`` / ``kept``, from §4's writer and §6's anchor rule).

This is the wiring the two lanes meet at.  Lane ``v2dsfagl`` owns §2's
``model/placement.py`` and §3's DSF round-trip; what lives here is the
half §4 / §6 own: given the re-seat plan the pipeline already writes
(``<ICAO>.rebake.json`` — the pack read once, its welded PARTS and the
pack-wide ε-CONTACT graph) and the emitted DESIGN SURFACE, produce the
``Split`` records — bodies, classes, anchors, offsets, the files that
would be written — and the ``kept`` records for the placements that stay
exactly as authored.

NOTHING IS WRITTEN HERE.  The write half is the join with ``v2dsfagl``
(§3 step 2b assigns the new ``OBJECT_DEF`` indices), and the spawner
wires it; this module's product is data, and ``tools/obj8_split_report.py``
renders it.

BODY FORMATION IS ``emit/clusters``' LAW, WITHOUT THE MESH
----------------------------------------------------------

The bodies ARE the split, so nothing new is derived here.  The one thing
that changes is that the split is a CUT OF A FILE, and a file's bodies
are per PLACEMENT — so only the intra-placement half of 10i/10u is in
play, and that half needs no mesh at all:

* an ε-contact edge INSIDE one placement is NEVER cut (10i (1)) — ground
  to ground, ground to elevated, elevated to elevated (10u (1)): one
  placement's touching set is ONE body.  The seat's cross-placement cut,
  the only rule reading a seat target, does not apply to a file cut;
* a LINE OBJECT binds nothing (10bb): each line component is its own
  body anchored at its own mid-foot, so a fence drapes segment by
  segment instead of chaining 38 parts onto one foot;
* an ELEVATED DECK abutting a kerb (10ay/11a) takes no anchor of its own
  (§6): inside the placement it is already the same body, and across
  placements this reports the merge target and keeps the deck's
  placement as authored — moving geometry BETWEEN two authored files is
  not §4's writer.

THE CLASS OF A BODY (§6) is read off the plan and the emitted surface:
``basin`` when the body's lowest component stands inside an emitted
``structure_rim`` ring (the basin was cut to these members, 10ba, so
containment IS the membership test at this stage; §14a then asks which
of those members FORM the pit and which merely stand in it); ``deck``
from the member's deck verdict; ``plate_only`` from its wall-plate seat
(05n-4); ``line_segment`` from the part's own 10bb verdict; ``skirted``
from 10ag's reader; ``building`` when a skirt-less body stands inside an
emitted object pad; else ``other``.
"""
from __future__ import annotations

import dataclasses as _dc
import functools as _functools
import json
import math
import os as _os
import typing as _t

from ..model import pulse as _pulse
from ..model.rebake import Member, Part, RebakePlan, Unit
from . import anchor_rule as _ar
from . import basin_ring as _br
from . import line_object as _lo
from . import obj8_split as _split
from . import placement_carrier as _pc
from .placement_carrier import coarsen, is_elevated   # noqa: F401  (§9 / §13)
from . import own_ground_coarsen as _ogc
from . import soft_group as _soft
from . import soft_join as _soft_join
# §2's RECORDS live next door (the 1,000-line law) and are re-exported:
# every caller and every twin reads them as this module's.
from . import placement_atom as _atom
from . import footprint_unit as _fu
from .placement_record import Body, Kept, Split, SplitSet
from .placement_record import Staged as _Staged   # noqa: F401
# §16e (3): THE BRIDGE FAMILY (the deck's own model footprint), next door
from . import bridge_family as _bf
from . import deck_riders as _riders                              # #2086
# issue #127: a body the carrier search left bare rides what it is welded
# to.  (The carrier question and its cut — ``_footless_targets``,
# ``_carrier_pieces`` — are ``placement_body``'s, re-exported below.)
from .placement_targets import welded_carriers          # noqa: F401
from .placement_targets import weld_own_ground as _weld_own_ground
# THE PLAN AND GRADED-DOC READERS live next door (the 1,000-line law,
# moved by lane ``v2bridgecontact``) and are re-exported: every caller
# and every twin — ``engine_v2``, ``obj8_split_report``, the replay —
# reads them as this module's names, which they remain.
from .placement_read import (PAD_FACE_ROLE, RIM_BREAKLINE_KIND,  # noqa: F401
                             DECK_REF_PREFIX, decks_from_graded,
                             decks_from_graded_doc,
                             pads_rims_from_graded,
                             pads_rims_from_graded_doc, plan_units_with,
                             read_plan)
from . import placement_deck as _deck                            # §49
from . import free_column as _fcol                               # #1908
from . import terrain_base as _tb                                # #1884 r2
from . import isolated_seat as _iso_seat                         # §9a
from . import footprint_view as _fview                           # RULINGS 2026-12-02a
from . import group_anchor as _ganchor                           # stage 5 (V5)
from . import written_group as _wgroup                           # RULINGS 2026-12-03b
from . import one_zero as _oz                                    # RULINGS 2026-12-04a/b
from .cut_portal_seat import PORTAL_PLATE as _PORTAL_PLATE       # 12-04a (6) tunnels

__all__ = ["Body", "Split", "Kept", "SplitSet", "read_plan", "plan_units_with", "build_splits", "coarsen",
           "is_elevated",
           "authored_offset", "pads_rims_from_graded", "pads_rims_from_graded_doc",
           "decks_from_graded", "decks_from_graded_doc"]




# ── the cuts and the bodies of one placement (``placement_cut``) ─────────
# §10's segment cut, §16 (2)'s terrain cut and the body formation they
# feed live next door (the 1,000-line law); they are re-exported here
# because every caller and every twin reads them as this module's.
from . import placement_seat_tilt as _pst  # noqa: E402
from . import placement_leaves as _leaves  # noqa: E402
from .placement_cut import (GEOM_CELL_M, GEOM_PTS_MAX,  # noqa: E402
                            GROUND_CELL_M, _atom_targets,
                            _carrier_pieces, _footless_targets,
                            _cut_parts_by_terrain, _LineCutter, _part_zero,
                            _plan_span_m, _Raw, _raw_bodies, _rim_of,
                            _geom_ground, authored_latlon, pristine_path,
                            segment_anchor, surface_many, thin_points)
from .placement_body import isolated_raws  # noqa: E402  (§9a A1 §3.4)


# ── the authored frame and the body FILING: ``airport/placement_file``
# (issue #303, the 1,500-line split point); re-exported, so every
# caller's and every twin's import path is unchanged ──
# #1214: the airside hard deck (class A) and the one-zero groups live next
# door; the round-2 private names stay importable from here
from . import cut_deck_seat as _cds  # noqa: E402
from . import entrance_seat as _ens  # noqa: E402
from . import split_guard as _sg  # noqa: E402
from . import deck_plates as _dpl  # noqa: E402
from . import cut_rise as _rise  # noqa: E402
from . import drawn_anchor as _da  # noqa: E402
from . import terrain_shaped as _tsh  # noqa: E402
from .airside_deck_seat import (  # noqa: E402
    airside_deck as _airside_deck, airside_frame as _airside_frame,
    refused_bridge as _refused_bridge)
from .open_frame_seat import (  # noqa: E402
    OPEN_KINDS as _OPEN_KINDS, body_root as _body_root,
    carried_lift as _carried_lift, frame_lifts as _frame_lifts,
    frame_zero as _frame_zero, group_key as _group_key,
    group_zero as _group_zero, open_zero as _open_zero, at_zero as _at_zero,
    loose_to as _loose_to,
    plate_led as _plate_led,
    rigid_open as _rigid_open, root_zeros as _root_zeros,
    unit_root as _ofs_unit_root)
from .free_bridge_seat import (  # noqa: E402
    free_bridge_seat as _free_bridge_seat, free_bridge_zeros as _free_bridge_zeros,
    free_member as _free_member)
from .adapted_riders import member_zeros as _adapted_member_zeros  # noqa: E402
from .placement_file import (  # noqa: E402,F401
    OWN_GROUND, authored_offset, _carried_file, _cut_and_file,
    _deck_rider, _geom_hull, _geom_pts, _group_bodies,
    _note_tilted_kept_whole, _own_ground_file, _split_by_unit)



def _rides_frame(ring: _t.Any, on_fraction: float, body: _t.Any) -> bool:
    """A body of a framed cut standing in its ring, not already seated as a
    deck (owner 2026-11-05 §0.5; ``cut_deck_seat.stands_in``)."""
    return not _cds.seated(body) and _cds.stands_in(body, ring, on_fraction)


def _unseated(body: _t.Any) -> bool:
    """A body no deck seat placed (``cut_deck_seat.seated``)."""
    return not _cds.seated(body)


def _keeps_seat(ring: _t.Any, on_fraction: float, seats: _t.Sequence, body: _t.Any) -> bool:
    """A body a refused bridge frame's zero leaves at its own seat: a deck
    seated over the pack's cut, a body riding one (#1883), or a framed
    cut's body in its ring (:func:`_rides_frame`)."""
    return ((ring is not None and _rides_frame(ring, on_fraction, body)) or _cds.seated(body)
            or _cds.seat_under(body, seats, on_fraction) is not None)


#: ``b``'s seat when its tilt is APPLIED (baked), else None (#2060 r2)
_applied = _pst.applied_seat


def _formed_bodies(st: _t.Any, u: _t.Any, decks: _t.Any, surface: _t.Any,
                   counts: dict[str, int], by_class: dict[str, int],
                   tilt_shared: _t.AbstractSet[tuple[int, int]],
                   frame_seats: _t.Mapping[tuple, _t.Any], *,
                   deck_on_fraction: float, deck_edge_m: float,
                   deck_under_m: float, seat_tilt_max_deg: float,
                   split_tol_m: float, foot_band_m: float,
                   grouped: _t.Any = None) -> list:
    """A staged member's GROUP bodies — its carrier slots, in candidate
    order — formed: grouped, deck-seated (§49) and seat-tilted (10-01k Q1,
    14p (1)).  Pure; #2060 r3 (T1) forms every member's before any is cut."""
    m = st.m
    bodies = ([] if st.footless
              else _group_bodies(st.raw, st.groups, m, u, counts, by_class,
                                 st.part_boxes, st.ground_off, st.bridge,
                                 st.geom_boxes))
    # §49: a body on an emitted deck face seats on the deck
    bodies = [_deck.deck_seat(b, u, m, decks, on_fraction=deck_on_fraction,
                              edge_m=deck_edge_m, surface=surface,
                              under_m=deck_under_m, counts=counts)
              for b in bodies]
    # 10-01k Q1 (#162): and a POST-FEET body with no floor plane is seated
    # by its own TILT — after the deck, which may have moved its anchor and
    # so the surface its feet read against
    return [_pst.seat_tilt(b, u, m, surface=surface,
                           max_total_deg=seat_tilt_max_deg,
                           foot_tol_m=split_tol_m, band_m=foot_band_m,
                           counts=counts, shared=(st.mi, k) in tilt_shared,
                           frame_seat=frame_seats.get(_pst.frame_key(b.anchor)),
                           grouped=grouped)
            for k, b in enumerate(bodies)]


def _in_group_share(gw: _t.Mapping[int, tuple], zeros: _t.Mapping[str, tuple],
                    solo: _t.AbstractSet[str], frame: str, pids: _t.Iterable[int]) -> bool:
    """Stage 4 R2 (RULINGS 2026-12-02a): are ``pids`` (a body's parts) in
    a footprint-view group share of frame ``frame`` that holds two or more
    objects -- a share with a rule zero (``zeros``, ``root_zeros``) that
    is not ``solo``?  Such a body is never seat-tilted, alone or as a
    frame."""
    r = _body_root(_PidsOf(frozenset(pids)), gw)
    if r is None:
        return False
    k = _group_key(r, frame)
    return k in zeros and k not in solo



def build_splits(plan: RebakePlan, surface: _ar.Surface,
                 pads: _t.Sequence[_ar.PadRing] = (),
                 rims: _t.Sequence[_ar.RimRing] = (),
                 *, write: bool = True, split_tol_m: float = 0.0,
                 elevated_base_m: float = 0.0, line_segment_m: float = 0.0,
                 line_stations_max: int = 0, line_ratio: float = 0.0,
                 line_max_h: float = 0.0, line_ribbon: _t.Any = None,
                 foot_band_m: float = 0.0,
                 coarsen_reach_m: float = 0.0,
                 contact_eps_m: float = 0.0, rigid_reach_m: float = 0.0,
                 bind_ground_m: float = 0.0,
                 # #610/#625: the roof witness's own cap (``[terrace]
                 # pad_terrace_floor_m``); 0 disarms the witness
                 roof_bind_m: float = 0.0,
                 cluster_min_m2: float = 0.0, touch_m: float = 0.0,
                 connector_span_m: float = 0.0,
                 chain_min_height_m: float = 0.0,
                 # RULINGS 2026-10-14p (3) (#709): ``[placement]
                 # piece_reach_m`` — a building's small pieces ride its
                 # walls within this; 0 disarms
                 piece_reach_m: float = 0.0,
                 # S6 CONTENTS (issue #30 / #10): a leaf inside a walled
                 # host rides the host's unit; 0 disarms
                 contents_min_fraction: float = 0.0,
                 # §16g (10) (4) AMENDED (RULINGS 2026-09-27a (1)): a
                 # spanning sheet links the walled bodies it overlaps
                 sheet_chain_min_fraction: float = 0.0,
                 # §16g (2) AMENDED (owner RULINGS 2026-09-17x (1))
                 airside_floor: bool = False,
                 # RETIRED (owner RULINGS 2026-09-17t: "Pad datum: median,
                 # one rule for both seats").  §16g (10) (9) (2)'s low-side
                 # pad reading is gone from ``footprint_unit``; the keyword
                 # is kept only so ``src/auto_patch/engine_v2.py`` (another
                 # lane's file) still calls this, and it is READ BY NOTHING.
                 low_side: bool = False,
                 abutment_step_m: float = 0.0,
                 abutment_walk_max_m: float = 0.0,
                 abutments: _t.Sequence[tuple[int, int]] = (),
                 # §49: the emitted DECK FACES (``placement_read.decks_from_
                 # graded_doc``) and ``[deck] on_fraction``; a body on one
                 # seats at the deck's LOW END (``placement_deck``)
                 decks: _t.Sequence[_ar.DeckFace] = (),
                 deck_on_fraction: float = 0.5,
                 deck_edge_m: float = 0.0,
                 deck_under_m: float = 0.0,
                 # 10-01k Q1 (#162): a FEET-verdict post base over a graded
                 # apron is seated by TILTING THE BODY, capped here
                 # (``[placement] seat_tilt_max_deg``); 0 disarms the seat
                 seat_tilt_max_deg: float = 0.0,
                 # RULINGS 2026-10-14p (1) (#708): a SHARED FRAME tilts as one
                 # up to ``[placement] frame_tilt_max_deg``; 0 keeps it level
                 frame_tilt_max_deg: float = 0.0,
                 # owner RULINGS 2026-10-14g (3): the pack DSF's rows (the
                 # authored kind and elevation of each placement) and
                 # ``[placement] authored_keep_tol_m`` — a placement whose
                 # bodies would all land within it of the authored seat is
                 # not split.  Either absent / 0 disarms.
                 rows: "_t.Sequence | None" = None,
                 authored_keep_tol_m: float = 0.0,
                 # owner RULINGS 2026-10-14d (1): the base slabs that DRAPE
                 # (``slab_drape.drape_plan``: member id -> components) and
                 # the draped writer's law (``obj8_drape.DrapeLaw``)
                 drape: "_t.Mapping[str, frozenset[int]] | None" = None,
                 drape_law: _t.Any = None,
                 # #1903: the DSF's tile ``(west, south, east, north)``; a body
                 # anchored off it keeps its seat by its row
                 # (``split_guard.on_tile``).  ``None`` disarms
                 tile_box: "tuple[float, float, float, float] | None" = None,
                 # #1884: ``routable(lat, lon)`` — another DSF of the pack
                 # carries a body standing there (``tile_route``)
                 routable: "_t.Callable[[float, float], bool] | None" = None,
                 # #2075: the ``sim/exclude_obj`` boxes of the packs drawn
                 # above this one (``exclusion.boxes_above``); a body is
                 # drawn exactly when its placement is (``drawn_anchor``)
                 exclusions: _t.Sequence = (),
                 # #1908: ``free_column.law_of([placement])``; ``None`` disarms
                 free_column: "_fcol._ColumnLaw | None" = None,
                 # §9a (#2063 round 3, RULINGS 2026-11-13y (5)): an ISOLATED
                 # share stands on its lowest contact feet
                 # (``isolated_seat``) — ``[cockpit] motion_step_m`` (0
                 # disarms), ``[placement] group_span_max_m`` and the sibling
                 # plans' part outlines (``isolated_seat.outlines``)
                 motion_step_m: float = 0.0,
                 isolated_span_max_m: float = 0.0,
                 isolated_foreign: _t.Sequence = (),
                 # §9a A1: ``[placement] isolated_base_min_fraction`` — with
                 # ``chain_min_height_m`` the WALLED-BASE witness (I7/I8);
                 # 0 disarms both
                 isolated_base_min_fraction: float = 0.0,
                 # §9a I9 (#2074): ``[placement] isolated_sheet_max_aspect``
                 # — a ground sheet keeps today's seat; 0 disarms
                 isolated_sheet_max_aspect: float = 0.0,
                 # #2110 R3 (RULINGS 2026-11-16k/u/v): ``touch_seat.law_of(
                 # [placement])`` -- touching buildings seat as one group at
                 # the lower; ``None`` disarms
                 touch_seat: _t.Any = None,
                 # #2144 P2: ``deck_profile.law_of(structures)`` -- a deck
                 # touching buildings at two levels is warped; ``None`` disarms
                 deck_warp: _t.Any = None,
                 # RULINGS 2026-11-19j: ``split_bar.law_of([placement])`` -- a
                 # placement whose bodies' seats agree within the ground bar
                 # is written whole; ``None`` disarms
                 split_bar: _t.Any = None
                 ) -> SplitSet:
    """Every placement of ``plan`` cut into its bodies (module doc), the
    bodies COARSENED by ``split_tol_m`` (``[placement] split_tol_m``, 11e
    (1)) and each anchored by the generic rule of 11e (2).
    ``write`` False skips the OBJ8 cut itself and reports bodies only —
    the cheap pass when the question is the body COUNTS.

    A LINE OBJECT whose body spans more than ``line_segment_m``
    (``[placement] line_segment_m``) is first cut into SEGMENTS by
    triangle station (11f (2), :class:`_LineCutter`) — the segments are
    bodies like any other and go on to coarsen and be cut with them, so a
    fence over flat ground still lands in one file.  ``line_ratio`` /
    ``line_max_h`` are 10bb's own ``[rebake]`` shape keys (``line_ribbon``
    the ground-ribbon law, ``line_object.RibbonLaw``, spec 2068 A3 R4) and
    ``foot_band_m`` the plan's ``[basin] contact_band_m``; with any of
    them zero the segment cut is not armed and the pre-11f reading
    stands.

    §13 (owner RULINGS 2026-09-11r/s) rules the ELEVATED body: one whose
    file's intended zero is not the ground (:func:`is_elevated`) NEVER has
    a file of its own — it joins its CARRIER at its authored offset, no
    vertex rewrite, relative heights intact.  §14 (11u/11v) rules the
    FOOTLESS placement the same way.

    §15 (owner RULINGS 2026-09-11ae) rules WHICH body is the carrier, and
    that makes the whole walk one UNIT-WIDE question in four passes:

    1. every member is BODIED — its parts classed, anchored, judged
       elevated or footed;
    2. every FOOTED member's ground bodies are coarsened (§9),
       PLAN-OVERLAP BOUND (§14 (3)) and the bond RE-CUT where the bound
       group's terrain spans more than ``split_tol_m`` (§15 (2)); each
       resulting group is a carrier CANDIDATE;
    3. every ELEVATED body and every FOOTLESS placement takes the
       candidate it STANDS OVER — largest plan overlap, else largest
       contact, else nearest, across the unit and every resource alike
       (§15 (1)); a §14a (2) FLOOR member takes none.  A carrier in the
       same member is a group the body JOINS; one in another member is a
       file the body RIDES, at that file's anchor and ``y_zero``;
    4. the members are CUT, carriers first.

    Only a unit holding NO footed body at all still keeps a placement
    whole, with the reason ``footless_no_carrier`` — counted and reported
    by name rather than guessed at.

    ``abutments`` are the plan's own 10ay pairs when the caller lifted
    them out of a later-versioned plan (``read_plan``); by default the
    plan's own are used."""
    # flat-pad spec §3 C16 (RULINGS 2026-09-30r, Q-111b option (1)): a
    # unit platform CUT into flat blocks is cut in the OBJECT too — every
    # contact pair straddling two blocks of one unit is dropped here, once,
    # so every reader below sees two bodies where the neck was
    from . import pad_block_seat as _pbs
    # issue #126: the contact graph BEFORE the neck sever — a group welded
    # across the neck is a straddler, and only the uncut graph can say so
    _welded = _pbs.neighbours(plan)
    plan, abutments, _blk_counts = _pbs.sever(plan, pads, abutments)
    if not _blk_counts.get("block_parts"):
        _welded = None
    intra: dict[int, list[tuple[int, int]]] = {}
    member_of_pid: dict[int, tuple[int, int]] = {}
    for ui, u in enumerate(plan.units):
        for mi, m in enumerate(u.members):
            for p in m.parts:
                member_of_pid[p.pid] = (ui, mi)
    # §16c (7): and the UNIT's own pairs, cross-member ones included —
    # a terminal is authored as walls, roofs and skylights in separate
    # RESOURCES that touch, and §16c (6) bound only within one member
    unit_pairs: dict[int, list[tuple[int, int]]] = {}
    for a, b in plan.contacts:
        ka, kb = member_of_pid.get(a), member_of_pid.get(b)
        if ka is None or kb is None or ka[0] != kb[0]:
            continue
        unit_pairs.setdefault(ka[0], []).append((a, b))
        if ka == kb:
            intra.setdefault(id_of(ka), []).append((a, b))
    pairs = tuple(abutments) or tuple(getattr(plan, "abutments", ()) or ())
    pairs = tuple(plan.contacts) + pairs

    splits: list[Split] = []
    kept: list[Kept] = []
    #: #232: the kept-whole placements whose authored file carries a seat
    #: directive — reported for the owner's rule, never changed
    tilted_whole: list[tuple[int, str, tuple[str, ...]]] = []
    whole: list[Split] = []
    #: 12-03b: (rider placement, body) -> (kept carrier placement, its slot)
    _kept_slots: dict[tuple[str, int], tuple[str, int]] = {}
    # 14g (1): a §18 RE-SEATED row is the law's seat, never the author's lift
    from . import authored_seat as _aseat
    reseated = _aseat.reseated_rows(getattr(plan, "authored_seats", ()) or ())
    # 26d (#1331): the pack object cuts' rings, published on the seat records
    _cuts = _cds.cut_rings(getattr(plan, "authored_seats", ()) or ())
    # #1883 r3 B1: a pack cut's frame at the zero its floor was read at
    _floor_zero = _tsh.frame_zeros(getattr(plan, "authored_seats", ()) or ())
    _fseats: list = []

    def _frame_seats() -> list:
        """#1883: every frame deck piece seated over the pack's cut, read once
        (``cut_deck_seat.cut_seats``): what the frame's riders stand on."""
        if not _fseats:
            _fseats.append([sb for uu in plan.units for x in uu.members
                            if getattr(x, "id", "") in _floor_zero
                            for sb in _cds.cut_seats(
                                x, getattr(x, "origin", None) or tuple(uu.anchor), surface,
                                _cuts, abutment_step_m, deck_on_fraction)])
        return _fseats[0]

    def _rides_frame_decks(r, mm, seats):
        """#1883: each body of a frame rider standing on a seated deck piece
        takes that piece's zero (``cut_deck_seat.seat_under``)."""
        for zero in sorted({z for b in r.bodies
                            if (z := _cds.seat_under(b, seats, deck_on_fraction)) is not None}):
            r = _at_zero(r, mm, zero,
                         lambda b, _q=zero: _cds.seat_under(b, seats, deck_on_fraction) == _q,
                         f"on its frame's deck seated over the pack's cut at {zero:.2f} (#1883)")
        return r
    # ...whose deck pieces stand OVER the cut: never draped onto it as a base
    # slab (LGAV Trench_00's road decks were draped 12 m down to the floor)
    drape = {k: v for k, v in (drape or {}).items() if k not in _floor_zero}
    # #1903: ...and the placements those cuts are (their own roofs' end lines)
    _cut_ids = frozenset(str(r.get("id")) for r in getattr(plan, "authored_seats", ()) or ()
                         if hasattr(r, "get") and r.get(_cds.CUT_RING))
    # #1747: each entrance face's zero at its portal (``entrance_seat``)
    _entr = _ens.entrance_zeros(getattr(plan, "authored_seats", ()) or ())

    def _on_tile(r, mm):
        # #1903: a body off the DSF's tile keeps its seat (``split_guard``)
        return _sg.on_tile(r, tile_box, lambda b: _ens.face_zero(b, mm, _entr),
                           routable)

    def _drawn(r, mm=None, fp=None):
        # #2112: a deck in plates seats each plate on its own end lines
        # (``deck_plates``), then (#2075) no body is anchored where X-Plane
        # drops it (``drawn_anchor``)
        r = _dpl.split_record(r, mm, fp, surface, counts)
        r = _da.drawn_as_placed(r, exclusions, surface, tile_box, counts)
        # #2356 row 21: no body drapes on a walled cut's rise (``cut_rise``)
        return _rise.bodies_off_rise(r, getattr(surface, "rises", None), surface)
    counts: dict[str, int] = {"placements": 0, "split": 0, "kept": 0, "bodies": 0,
                              "files": 0, "one_body": 0, "anim": 0, "unparsable": 0,
                              "no_bodies": 0, "write_error": 0,
                              # §13 (3) / §14 (4) / §15's reported classes
                              "footless": 0, "elevated_own_files": 0,
                              "footless_carried": 0, "footless_no_carrier": 0,
                              # issue #31
                              _fu.UNIT_CARRY: 0,
                              "basin_bodies_bound": 0, "bodies_plan_bound": 0,
                              "groups_re_cut": 0, "elevated_ride_other_file": 0,
                              "footless_own_ground": 0}
    counts.update(_blk_counts)
    refused: dict[str, int] = {}
    by_class: dict[str, int] = {}

    # §16e (3): ONE CUTTER PER MEMBER, and the DECK FOOTPRINTS derived
    # ONCE PER PLAN from the very same cutters.  A deck is parsed once
    # for the whole stage: the parse IS what the plan stage costs (618 of
    # OTHH's members parsed twice was 42 s of it, 11ak), so the footprint
    # pass must add none.
    # ONLY A DECK IS CACHED: the cutter holds the member's parsed OBJ8,
    # and a pack-wide cache would hold every one of them at once (OTHH is
    # 9.4 M triangles).  A deck is asked for twice — here and in pass 1 —
    # and there are ten of them at OTHH.
    _cutters: dict[int, "_LineCutter"] = {}

    def _cutter_for(ui: int, mi: int, m) -> "_LineCutter":
        hit = _cutters.get(id_of((ui, mi)))
        if hit is not None:
            return hit
        _cmp = {p.pid: p.comp for p in m.parts}
        _pairs = tuple((_cmp[a], _cmp[b])
                       for a, b in intra.get(id_of((ui, mi)), [])
                       if a in _cmp and b in _cmp)
        hit = _LineCutter(m, line_segment_m, line_stations_max,
                          foot_band_m, line_ratio, line_max_h,
                          plan.units[ui].anchor[0], plan.units[ui].anchor[1],
                          line_ribbon=line_ribbon,
                          contact_eps_m=contact_eps_m,
                          contact_pairs=_pairs,
                          rigid_reach_m=rigid_reach_m,
                          rigid_span_max_m=_atom.RIGID_CLUSTER_SPAN_MAX_M)
        if m.deck_kind in ("flag", "signature"):
            _cutters[id_of((ui, mi))] = hit
        return hit

    _pulse.tick("placement: deck footprints")             # issue #1213
    prints = _bf.deck_prints(plan, _cutter_for)
    counts["bridge_deck_footprints"] = len(prints)
    # #2086: a bridge authored as a deck and the structure riding it seats
    # as ONE free-standing bridge (``deck_riders``)
    _rides = _riders.riding_frames(plan, prints)
    counts["bridge_frame_riders"] = sum(1 for (ui, mi), d in _rides.items() if d != mi)
    _ride_datum = _riders.FrameDatums(plan, _rides, abutment_step_m,
                                      abutment_walk_max_m, split_tol_m)

    # §9a (#2063 round 3): the ISOLATED shares, read once per plan.  A1
    # §3.4: the election below is held WITH them present — every pass runs
    # on today's raws, the shares' raws wait beside, and ``vacate`` swaps
    # them in before the cut
    # RULINGS 2026-12-02a stage 2: THE UNIT RELATION is the footprint view's
    # groups (read at load, carried by the plan): every grouping below reads it
    _groups = _fview.plan_groups(plan)
    # V3 (#2381): a CUT connector parts its group here as in the patch half
    # (``footprint_unit``, ``placement_family``); it takes no group zero
    _groups, _decks = _fview.cut_view(plan, _groups, connector_span_m, touch_m, counts)
    _pulse.tick("placement: isolated shares")
    _iso = _iso_seat.shares(plan, surface, pads, rims, decks, groups=_groups,
                            reach_m=rigid_reach_m, span_max_m=isolated_span_max_m,
                            split_tol_m=split_tol_m, step_m=motion_step_m,
                            foreign=isolated_foreign, counts=counts,
                            wall_min_h_m=chain_min_height_m,
                            base_min_fraction=isolated_base_min_fraction,
                            sheet_max_aspect=isolated_sheet_max_aspect)
    _pulse.tick("placement: plan-wide seats")
    _pw, _seats = _fu.plan_wide_seats(plan, surface, pads, touch_m,  # §16g (1)
                                      cluster_min_m2, counts,
                                      connector_span_m,  # §16g (6)
                                      chain_min_height_m,  # §16g (10) (4)
                                      contents_min_fraction,  # S6
                                      sheet_chain_min_fraction,  # 27a
                                      level_tol_m=split_tol_m,  # 10n (3)
                                      piece_reach_m=piece_reach_m,  # 19u
                                      rims=rims, column=free_column)  # #2118
    _unit_seats = tuple(_seats)    # (``_seats`` is a unit's deck seats below)
    _cut_log: dict[int, tuple] = {}     # #2110 R3: each written record's cut
    _gated: dict[str, str] = {}         # #2110 R3: frames no group pass moves
    # #1214 round 3, R5 (owner RULINGS 2026-10-22o): one zero per CONNECTED
    # unit — the pieces the pad-level and block passes cut put back together
    _gz_air: dict[str, tuple[float, int]] = {}           # 23e: airside wins
    _gz_solo: set[str] = set()                           # #2060: one-member shares
    _gz_led: set[str] = set()      # #2060 r2: shares whose tilted frame kept its zero
    # #2060 r2 (R4): the units of the written files baking an applied seat,
    # and the units the unit-carried pieces ride -- what the counts read
    # stage 2: one zero per (group, frame) share by the rules in force
    _gw = _fview.group_seats(_groups, _pw or {})
    _gz = _root_zeros(_gw, plan, surface, counts, _gz_air,   # 22q: airside first
                      solo_out=_gz_solo)
    # spec one-seat A1 (RULINGS 2026-12-04a (0), 12-04b (1)/(2)): ONE zero per
    # GROUP -- B1's published seat, else today's share zeros reduced -- the
    # last seat of every record's chain (``_seat_chain``); every frame of a
    # group is keyed ``root|`` (``one_zero.keyed``)
    _one = _oz.seats(plan, _gw, _gz, _gz_air, _pw or {}, counts, surface=surface,
                     band_m=foot_band_m, contact_tol_m=split_tol_m,
                     standing_m=elevated_base_m, isolated=_iso)
    _standing_roots = _oz.standing_roots(plan, _gw, elevated_base_m)
    _gz1 = _oz.keyed(_one)
    _gz1_solo = _oz.solo_keys(plan, _gw)
    # 12-04a (6) / 12-03d: the SOFT groups keep their own ground; read once
    # here and again by the soft join at the end
    from .free_line import free_law as _free_law
    _softp = _soft.soft_pids(plan, _groups, _free_law().solid)
    _soft_roots = frozenset(_fview.group_root(_groups[q]) for q in _softp
                            if _groups.get(q, _fview.FREE) != _fview.FREE)
    # stage 5 (V5): one DSF point per (group, tile), elected once
    _gpts = _ganchor.elect(plan, _gw, _gz, surface, exclusions,
                           tol_m=authored_keep_tol_m, band_m=foot_band_m,
                           contact_tol_m=split_tol_m)

    def _reanchor(r, mm):
        r2 = _ganchor.reanchor(r, mm, _gpts, _root_of, surface, exclusions, counts)
        # a moved body's file is renamed: the Q5 / water holds its riders
        # read by name (``merged_into``) follow it
        _ganchor.carry_names(r, r2, mm, (_held, _afloat))
        return r2
    # Q5 (RULINGS 2026-12-02a): no group zero leaves a standing part afloat
    _float_bar = ((float(split_bar.bar_m), float(split_tol_m))
                  if split_bar is not None else None)

    #: stage 3: the file key of every viewed part -- its group, a free
    #: line its own (a free line is a body of its own, V1) -- except in a
    #: placement made WHOLLY of free lines (a vegetation object: no group
    #: to keep apart), whose lines share ONE key so §9's coarsening joins
    #: them where their zeros agree, as before stage 3.  One key per card
    #: wrote 33,560 files for one MMUN vegetation placement (1.0.608) and
    #: X-Plane hung loading the pack.
    _bw = dict(_gw)
    _all_free = {p.pid for u in plan.units for m in u.members
                 if m.parts and all(_groups.get(q.pid) == _fview.FREE for q in m.parts)
                 for p in m.parts}
    _bw.update((q, (f"{_fview.ROOT}line" if q in _all_free else f"{_fview.ROOT}line{q}",))
               for q, g in _groups.items() if g == _fview.FREE)

    def _root_of(b: _t.Any) -> "str | None":
        return _body_root(b, _gw, _file_root)

    def _member_root(b: _t.Any, mm: _t.Any) -> "str | None":
        """spec one-seat A1: ``b``'s group -- its parts' (:func:`_root_of`),
        or for a body that names no part (a line SEGMENT) the group most
        of its components' parts are in, else its carrier's."""
        if getattr(b, "pids", ()):
            return _root_of(b)
        comps = set(getattr(b, "components", ()) or ())
        r = _root_of(_PidsOf(frozenset(p.pid for p in mm.parts if p.comp in comps)))
        return r if r is not None else _root_of(b)

    def _own_carriers(over: list, pids: frozenset) -> list:
        """spec one-seat A1 (RULINGS 2026-12-04b (1)): a piece of a group
        standing on the ground rides no OTHER group's body -- its group's
        zero seats it (``one_zero.own_group_carriers``)."""
        return _oz.own_group_carriers(
            over, _body_root(_PidsOf(pids), _gw) if pids else None, _standing_roots,
            lambda c: _body_root(_PidsOf(c.pids), _gw), counts)

    def _follow_own(m: _t.Any) -> frozenset:
        """12-03d: the member's components ``own_ground_coarsen`` joins."""
        return frozenset(p.comp for p in m.parts if p.pid in _all_free)
    # #1949 (RULINGS 2026-11-11f): a rail group meeting a walled pit stays
    # grouped with it; the more airside-visible of the two sets the frame
    _pit_join = _pit_joiner(plan, _gz, _gz_air, counts)
    _pit_shifts: dict[str, float] = {}
    # #1726: member id -> the zero of the terrain-adapted member it touches
    _az = _adapted_member_zeros(plan, surface)
    # a lifted footless piece a unit carries keeps its lift over the
    # carrier frame's, not over the carrier's zero (KMCI 1.0.480)
    _clift = _frame_lifts(plan, _pw or {})
    #: R5: a written body file -> its connected unit (a rider follows it)
    _file_root: dict[str, str] = {}
    # #1896: the files group_zero kept off their group over water — their
    # riders (``merged_into``) stay with them
    _afloat: set[str] = set()
    # Q5 (RULINGS 2026-12-02a): the files group_zero kept off their group
    # because its zero would float them -- their riders stay with them
    _held: set[str] = set()
    # owner RULINGS 2026-10-03e (#290): the decks that are a UNIT'S —
    # derived once per plan; their whole viaduct rides the unit's level
    _pulse.tick("placement: viaducts")
    _viaducts = (_bf.unit_viaducts(prints, plan, _pw, counts,
                                   surface=surface,  # 20av (#1179)
                                   bar_m=bind_ground_m) if _pw else {})
    _deck_by_key = {p.key: p for p in prints}
    # issue #1179: a viaduct is ONE connected piece of its deck's footprint
    _deck_by_key.update({k: v.print for k, v in _viaducts.items()
                         if v.print is not None})

    # #1908: every part of the plan by box, built only if a column asks
    _pix: list = []
    #: ``(unit, member, raw index) -> seat`` of each free-standing column
    _cols: dict[tuple[int, int, int], tuple] = {}
    # #1884 r2 (A): a body nothing carries, walled on its author's terrain
    _terrain = _tb.law_of(surface, plan, chain_min_height_m, elevated_base_m,
                          split_tol_m)

    # RULINGS 2026-09-29q: the ONE verdict's cut connectors (their decks
    # carry what is authored on them)
    from . import footprint_connector as _fc
    _st29q = _fc.verdicts_of(plan) if connector_span_m > 0.0 else None
    _cut29q = _fc.linear_pids(_st29q) if _st29q else frozenset()   # 29v
    _pulse.tick("placement: units")
    for ui, u in _pulse.each(list(enumerate(plan.units)),
                             "placement: units", "units"):
        # ── PASS 1: every member's bodies ────────────────────────────
        # §14a (2): each basin ring's DEPTH, read ONCE per unit — a pit is
        # authored as several resources on one row, so no member can read
        # it from its own parts
        staged: list[_Staged] = []
        for mi, m in enumerate(u.members):
            counts["placements"] += 1
            _cut0 = (counts.get("bodies_re_cut_by_terrain", 0)
                     + counts.get("bodies_re_cut_by_triangle", 0))
            # §16c (6): the member's OWN ε-contact edges ride the cutter
            # (``_cutter_for``), which a DECK member already has open
            # from §16e (3)'s footprint pass — one parse per member
            cutter = _cutter_for(ui, mi, m)
            raw = _raw_bodies(m, u, _groups, surface,
                              pads, rims, counts, cutter=cutter,
                              split_tol_m=split_tol_m,
                              elevated_base_m=elevated_base_m,
                              line_segment_m=line_segment_m,
                              line_stations_max=line_stations_max,
                              line_ratio=line_ratio, line_max_h=line_max_h,
                              line_ribbon=line_ribbon,
                              foot_band_m=foot_band_m,
                              coarsen_reach_m=coarsen_reach_m,
                              abutment_step_m=abutment_step_m,
                              abutment_walk_max_m=abutment_walk_max_m,
                              deck_own_ground_m=bind_ground_m,  # 30g (3)
                              ride=_ride_datum.of(ui, mi))
            counts["bodies_uncoarsened"] = \
                counts.get("bodies_uncoarsened", 0) + len(raw)
            elevated = frozenset(i for i, r in enumerate(raw) if r[4])
            counts["bodies_elevated"] = \
                counts.get("bodies_elevated", 0) + len(elevated)
            boxes = [_pc.box_of(r[3], r[0]) for r in raw]
            # a SEGMENT covers its own station span, not its parent
            # line's: its box IS its footprint (11f (2))
            part_boxes = [([boxes[i]] if r[5] else [p.box for p in r[0]])
                          for i, r in enumerate(raw)]
            # §16c (4): one authored TOP per part box — what a body
            # resting on this one rests ON, read where it overlaps
            _tops = cutter.part_tops(raw)
            part_tops = [list(v) for v in _tops]
            # §16d (1): the plan hull of a cut body's OWN TRIANGLES — the
            # box that says what the FILE will contain, beside the feet
            # box that says what it stands on
            geom_boxes = [(cutter.plan_box_of_tris(r[5]) if r[5] else None)
                          for r in raw]
            staged.append(_Staged(mi, m, list(raw), boxes, part_boxes, elevated,
                                  bool(raw) and len(elevated) == len(raw),
                                  cutter=cutter, surface=surface,
                                  part_tops=part_tops,
                                  geom_boxes=geom_boxes,
                                  terrain_cut=(counts.get("bodies_re_cut_by_terrain", 0)
                                               + counts.get("bodies_re_cut_by_triangle", 0)
                                               ) > _cut0))
            if staged[-1].footless:
                counts["footless"] += 1

        # §9a A1 §3.4: a share one of today's raws WELDS is refused; the
        # rest get their raws BESIDE today's (``placement_body.isolated_raws``)
        # — no pass below reads them; ``isolated_seat.vacate`` swaps them in
        _iso_raw: dict[int, dict] = {}
        if _iso:
            _wd = _iso_seat.welded(_iso, (r for st in staged for r in st.raw),
                                   counts)
            for st in staged:
                _ir = isolated_raws(st.m, _iso, st.cutter, surface, _wd)
                if _ir:
                    _iso_raw[st.mi] = _ir

        # §16e (3), read once per unit and published per body — the
        # rule and its whole reading live in ``bridge_family``.
        _bf.assign_bodies(prints, staged, counts)

        # ── PASS 2: the footed members' ground groups = the candidates ─
        cands: list[_pc.Candidate] = []
        for st in staged:
            if st.footless:
                continue
            raw, boxes, part_boxes = st.raw, st.boxes, st.part_boxes
            keys = [(i, r[2], len(r[3])) for i, r in enumerate(raw)]
            classes = [r[1] for r in raw]
            merged = coarsen(keys, split_tol_m, st.elevated, boxes,
                             attach_elevated=False, reach_m=coarsen_reach_m,
                             grounds=[r[7] for r in raw])
            # §14 (2)/(3): ONE RIGID OBJECT IS ONE BODY — every BASIN
            # body of the resource binds (its floor, walls and parapet
            # share the rim's one zero however far the pit's own depth
            # separates their terrain), and so does every pair of bodies
            # that OVERLAP IN PLAN, whatever the contact graph said.
            # the PART boxes, not the body hull: what stands over what
            # §14a (1): a basin's ARC pieces are held apart by their rim
            bind_keys = [_br.bind_key_of(r[2].reason) for r in raw]
            bound = _pc.bind_plan_overlaps(merged, part_boxes, classes,
                                           bind_keys=bind_keys)
            if len(bound) < len(merged):
                counts["bodies_plan_bound"] += len(merged) - len(bound)
                if any(c == _ar.BASIN for c in classes):
                    counts["basin_bodies_bound"] += 1
            # §15 (2): ...and a bond wider than the terrain it stands on
            # is re-cut by §9's own rule
            bound, n_recut = _pc.re_cut_by_terrain(
                bound, keys, split_tol_m, classes, [r[7] for r in raw],
                boxes, coarsen_reach_m)
            counts["groups_re_cut"] += n_recut
            # 14p (3) (#709): a building's small pieces ride its walls
            bound = _leaves.attach_leaves(bound, raw, part_boxes,
                                          reach_m=piece_reach_m,
                                          chain_min_height_m=chain_min_height_m,
                                          counts=counts)
            # STAGE 3 (RULINGS 2026-12-02a V6): ONE FILE NEVER STRADDLES
            # TWO GROUPS -- a body is the placement x group, so §9's
            # coarsening, the plan-overlap bind and the leaves join only
            # within one footprint-view group (S6's unit cut, keyed by group)
            if _bw:
                bound, n_split = _split_by_unit(bound, raw, _bw, _welded,
                                                pads, counts, st.m.resource)
                if n_split:
                    counts["groups_split_by_group"] = \
                        counts.get("groups_split_by_group", 0) + n_split
            st.groups = bound
            if len(bound) < len(raw) - len(st.elevated):
                counts["placements_coarsened"] = \
                    counts.get("placements_coarsened", 0) + 1
            for gi, g in enumerate(bound):
                feet = tuple(f for i in g for f in raw[i][3])
                parts = [p for i in g for p in raw[i][0]]
                _hull = _pc.hull_of(b for i in g for b in part_boxes[i]) \
                    or _pc.box_of(feet, parts)
                _allb = [b for i in g for b in part_boxes[i]]
                _allt = [v for i in g for v in st.part_tops[i]]
                _keep = _pc.foot_box_index(_allb)       # §16c (4)
                _fb = tuple(_allb[k] for k in _keep)
                _ft = (tuple(_allt[k] for k in _keep)
                       if len(_allt) == len(_allb) else ())
                # §16a (2): THE GROUND CHECK IS ON THE CARRIER, read ONCE
                # here — how far this body's own zero stands from the
                # ground under its OWN feet.  A body that fails it is
                # mis-anchored and would carry its error to whatever
                # rides it; the ground under the CARRIED body is never
                # compared (§16 (3)'s reading, deleted by 11aj).
                _anc = raw[_pc.senior_of(raw, g)][2]
                _off = _pc.anchor_ground_off(_anc, feet, surface)
                st.ground_off.append(_off)
                # THE FOOTPRINT, NOT THE FEET: a body's feet are SAMPLES
                # (``foot_samples_max``), and a 60 m hangar whose plan
                # recorded two of them has a two-point box — LEMD's
                # ``LEMD41`` b0, under which the T3 roof then "stood
                # over" nothing.  What a body covers in plan is its
                # PARTS' boxes (a SEGMENT's is its own station span).
                cands.append(_pc.Candidate(
                    # 14at: a candidate names a body SLOT, not a file —
                    # pass 3 may still replace this anchor, so the
                    # offset the file will bake is not known yet.  Pass
                    # 4 resolves the carrier's real file from
                    # ``file_of``; this spelling survives as its
                    # fallback and in the reasons that quote it.
                    st.mi, _split.body_resource_name(st.m.resource, gi),
                    _anc, frozenset(p.pid for p in parts), len(feet),
                    _hull, part_boxes=_fb, ground_off=_off,
                    group=gi,
                    # §16 (3): A CARRIER IS A SOLID — the class and the
                    # footprint fill decide whether this body may carry
                    # another body's zero at all
                    body_class=raw[_pc.senior_of(raw, g)][1],
                    fill=_pc.fill_of(
                        _pc.hull_of(b for i in g for b in part_boxes[i]),
                        [b for i in g for b in part_boxes[i]]),
                    # §16c (4): the candidate's TOP, authored — what a
                    # body resting on it would rest ON
                    top_y=(max(_allt) if _allt else
                           (st.cutter.top_y(parts) if st.cutter is not None
                            else None)),
                    part_tops=_ft))

        # STAGE 3 (RULINGS 2026-12-02a V6): THE BODY IS THE PLACEMENT x
        # GROUP, so nothing binds bodies here any more -- §16d (1)'s orphan
        # bodies (the writer gives a triangle no body owns to the nearest
        # one), §16c (7)'s contact bind and its senior-follow, §16f/§16g's
        # unit family bind and 10-03e's viaduct seat are deleted; one group,
        # one zero is ``open_frame_seat.group_zero``'s, last.
        forced: dict = {}
        # #1908: the unit's FREE-STANDING COLUMNS (a fallback alone never
        # carries one)
        if free_column is not None:
            for st in staged:
                if not st.elevated:
                    continue
                if not _pix:
                    _pix.append(_fcol.PartIndex(plan))
                _cols.update({(ui, st.mi, i): v for i, v in _fcol.free_columns(
                    st, ui, _pix[0], free_column, surface,
                    elevated_base_m).items()})
        # RULINGS 2026-09-29q (#98): a CUT connector's rail top and floor
        # ride the DECK — the authored unit's own body — never the station
        # unit the §16c (7) contact bind above handed them to
        _rides29q: dict = {}
        if _cut29q:
            _rides29q = _fc.deck_riders(
                plan, ui, staged, cands, _cut29q,
                contacts=unit_pairs.get(ui, ()), counts=counts)
            forced.update(_rides29q)
        def _viaduct_carrier(st, grp, ui_, cands_, staged_):
            fr = _bf.frame_of(st.m)
            if fr is None or st.m.deck_kind in ("flag", "signature"):
                return None
            parts = [q for i in grp for q in st.raw[i][0]]
            for k, v in sorted(_viaducts.items()):
                if v.frame != fr or v.unit != ui_:
                    continue
                if not _deck_rider(_deck_by_key.get(k), parts, foot_band_m,
                                   deck_edge_m):
                    continue
                dc = [c for c in cands_ if c.member == v.member]
                if not v.whole:
                    # issue #1179: the deck body of THIS connected piece
                    _sd = next((s_ for s_ in staged_ if s_.mi == v.member),
                               None)
                    dc = [c for c in dc if _sd is not None
                          and 0 <= c.group < len(_sd.groups)
                          and _bf.viaduct_of([v], [
                              q for i in _sd.groups[c.group]
                              for q in _sd.raw[i][0]]) is v]
                if not dc:
                    continue
                counts["viaduct_riders_to_deck"] = \
                    counts.get("viaduct_riders_to_deck", 0) + 1
                return (dc[0], "RULINGS 2026-10-03e rides its unit's "
                        "viaduct deck")
            return None

        # ── PASS 3: what does each elevated body STAND OVER? ──────────
        adj = _pc.unit_edges(pairs, {p.pid for m in u.members for p in m.parts})
        by_key = {(c.member, c.group): c for c in cands}
        # §16b (speed): the unit's SOLID candidates and their plan index,
        # computed ONCE — the class / fill tests and the "which candidate
        # could this body stand over" question do not depend on the body
        # asking, and per search they were 16 M and 11 M operations.
        _solid = []
        for c in cands:
            if c.body_class == _ar.LINE_SEGMENT:
                refused["line"] = refused.get("line", 0) + 1
            elif _cut29q and (c.pids & _cut29q):
                # RULINGS 2026-09-30m: a LINEAR cut connector carries only
                # what CONTACT binds to it (``deck_riders`` above), never
                # a body the carrier search would hand it
                refused["linear_connector"] = \
                    refused.get("linear_connector", 0) + 1
            else:
                _solid.append(c)
        #: stage 3: each group's senior footed candidate in this unit (most
        #: feet, then most parts) -- what an elevated piece of the group rides
        _by_group: dict = {}
        for c in _solid:
            _r = _body_root(c, _gw) if c.feet else None
            if _r is not None and (c.feet, len(c.pids)) > (
                    (_by_group[_r].feet, len(_by_group[_r].pids))
                    if _r in _by_group else (0, 0)):
                _by_group[_r] = c
        _index = _pc.CandidateIndex(_solid, u.anchor[0]) if _solid else None
        # stage 3: every footed candidate by plan box, asked by the contact
        # ground (``placement_boxes.contact_ground``), in the unit's order
        _all_ix = _pc.CandidateIndex(list(cands), u.anchor[0]) if cands else None
        _cand_ix = {id(c): k for k, c in enumerate(cands)}

        def _near_all(bx) -> list:
            if bx is None or _all_ix is None:
                return list(cands)
            return sorted(_all_ix.near(bx), key=lambda c: _cand_ix[id(c)])

        def _stands_over(bx, gboxes) -> set:
            """#610: the indices of the footed candidates a carried piece
            stands over in plan — §15 (1)(a)'s relation, the one the
            carrier search ranks (``stands_over_rank``)."""
            if bx is None or _index is None:
                return set()
            return {_cand_ix[id(c)] for c in _index.near(bx)
                    if c.feet and id(c) in _cand_ix
                    and _pc.stands_over_rank(bx, c.box, gboxes,
                                             c.part_boxes) > (0.0, 0.0)}
        # issue #127: every part id already written on a carrier (a
        # footed body's own pids on itself, a carried body's on its
        # carrier) and the bodies the search left with none — resolved
        # by WELD after every member has asked (``welded_carriers``)
        _placed = {p: c for c in _solid for p in c.pids}
        _no_carrier: list = []
        _rides_of: dict = {}
        _memo_of: dict = {}

        _gof: dict = {}

        def _groups_of(st) -> dict:
            """stage 3: ``view group root -> this member's file groups`` --
            read once per member after pass 2 (a file group only grows)."""
            hit = _gof.get(st.mi)
            if hit is None:
                hit = _gof[st.mi] = {}
                for gi, g in enumerate(st.groups):
                    r = _body_root(_PidsOf(frozenset(
                        p.pid for i in g for p in st.raw[i][0])), _gw)
                    hit.setdefault(r, set()).add(gi)
            return hit

        def _ride(st, grp, over):
            rides = _rides_of.setdefault(st.mi, {})
            _gz_memo = _memo_of.setdefault(st.mi, {})
            # the same cap the terrain cut takes (``[rebake]
            # line_object_stations_max``); 0 means uncapped
            for bi, c, why in _carrier_pieces(
                    st, grp,
                    over[:line_stations_max] if line_stations_max > 0 else over,
                    counts, split_tol_m):
                for i in bi:
                    for q in st.raw[i][0]:
                        _placed.setdefault(q.pid, c)
                if c.member == st.mi:
                    st.groups[c.group].extend(bi)   # its own file carries it
                    continue
                # §9 STILL RULES THE FILE: a carrier in another member
                # decides the body's ZERO, and where one of this
                # member's own groups already stands at that zero
                # (within ``split_tol_m``) the body joins it — same
                # height, one file fewer.  A split exists only where
                # the terrain differs under the object; §15 (1) says
                # WHICH terrain reading is the body's, not that it
                # must be written alone.
                cz = (None if c.anchor.surface_z is None
                      else float(c.anchor.surface_z) - float(c.anchor.y_zero))
                # #2110: and only a group CONTIGUOUS IN PLAN with the body
                # (§16b (1)'s coarsen reach, ``group_at_zero``) that MOVES
                # WITH THE CARRIER: the group zero moves each group on its
                # own later, and a group of another one carried the body
                # with it (LOWS 1.0.539: Terminal_LOWS_77's terminal pieces
                # 1.38 m under their walls)
                # STAGE 3 (RULINGS 2026-12-02a V6): the group that MOVES WITH
                # THE CARRIER is one of the carrier's own view group
                same = _pc.group_at_zero(
                    st.groups, st.raw, cz, split_tol_m, _pc.senior_of,
                    next((st.raw[i][7] for i in bi
                          if st.raw[i][7] is not None), None),
                    memo=_gz_memo, near=[st.boxes[i] for i in bi if st.boxes[i]],
                    boxes=st.boxes, reach_m=coarsen_reach_m,
                    allowed=_groups_of(st).get(_body_root(c, _gw), ()))
                if same >= 0:
                    counts["elevated_ride_own_file_same_zero"] = \
                        counts.get("elevated_ride_own_file_same_zero", 0) + 1
                    st.groups[same].extend(bi)
                    continue
                if not st.footless:
                    counts["elevated_ride_other_file"] += 1
                rides.setdefault((c.member, c.group), ([], why))[0].extend(bi)

        for st in staged:
            # §14 (1): a FOOTLESS placement is ONE body — a footbridge is
            # a rigid span and a terminal roof a rigid plate.  §16a (1):
            # and the only thing that divides either of them is their
            # CARRIER — the pieces are the carrier's terrain groups
            # intersected with the body's own footprint, one per group,
            # each riding that group's zero at the authored offset.
            # §16b (2): EACH PIECE FINDS ITS CARRIER WHERE IT STANDS.
            # §14 (1) took ONE carrier for a whole footless placement —
            # right for a rigid footbridge, wrong for a roof-panel
            # resource the ground under it divides: §16b (1) has already
            # cut every body into terrain groups, so a placement that IS
            # one rigid span is still one target, and one the terrain
            # divided asks per piece.
            targets = (_footless_targets(st, split_tol_m) if st.footless else
                       [([i], list(st.part_boxes[i])) for i in sorted(st.elevated)])
            # §14a (2): a FLOOR member takes NO carrier.  §16b (2) builds
            # the targets first (per terrain group, or per elevated body)
            # and the floor test then removes its members from every one
            # of them — the same exclusion §14a applied to §14 (1)'s
            # single whole-placement group, re-expressed over §16b's
            # pieces (``basin_ring.floor_bodies`` is the ONE test both
            # readings take).  A target left empty disappears.
            floor = _br.floor_bodies(st.raw)
            if floor:
                counts["basin_floor_own_ground"] = \
                    counts.get("basin_floor_own_ground", 0) + len(floor)
                targets = [(g, [b for i in g for b in st.part_boxes[i]])
                           for g in ([j for j in grp if j not in floor]
                                     for grp, _bx in targets) if g]
                st.own_ground.extend([i] for i in sorted(floor)
                                     if st.footless or i in st.elevated)
            # #1908: a basin floor is filed as itself, never as a column
            for i in floor:
                _cols.pop((ui, st.mi, i), None)
            # §16d (4) (13m) / §16g (4) (13bu): a carried body's ATOMS
            # each ask their own carrier question BEFORE the search.
            _atoms = []
            for grp, gboxes in targets:
                for sub in _atom_targets(st, grp, coarsen_reach_m):
                    if sub is grp:
                        _atoms.append((grp, gboxes, grp))
                    else:
                        # the SOURCE group is kept beside the piece: §16c
                        # (7)'s cluster membership is keyed by raw index,
                        # and a piece the atom cut made has none of its
                        # own — dropping it put the owner's footbridge
                        # back on its own ground instead of on the
                        # terminal it is bound to.
                        _atoms.append((sub, [b for i in sub
                                             for b in st.part_boxes[i]], grp))
                        counts["carried_bodies_cut_by_atom"] = \
                            counts.get("carried_bodies_cut_by_atom", 0) + 1
            targets = _atoms
            for grp, gboxes, src in targets:
                bx = _pc.hull_of(gboxes)
                _pids = frozenset(p.pid for i in grp for p in st.raw[i][0])
                # STAGE 3 (RULINGS 2026-12-02a V6): A GROUP CARRIES ITS OWN
                # -- an elevated piece rides its group's senior footed body
                # (the group's zero is ``group_zero``'s, last); the search
                # below is asked only for a piece no footed body of its
                # group stands under (none in this unit, or no group)
                _gc = (_by_group.get(_body_root(_PidsOf(_pids), _gw))
                       if _pids and not any((st.mi, i) in _rides29q for i in src)
                       else None)
                if _gc is not None:
                    counts["bodies_ride_their_group"] = \
                        counts.get("bodies_ride_their_group", 0) + 1
                    over = [(_gc, "rides its group's footed body "
                             "(RULINGS 2026-12-02a V6)")]
                else:
                    # §16c (7): IS THIS BODY PART OF A RIGID CLUSTER?  Then
                    # its zero is the cluster's and no search is asked.
                    # §16g (4): no FOOTLESS member, no distant cluster.
                    _f = _fu.cluster_zero_allowed(
                        sorted({forced[(st.mi, i)] for i in src
                                if (st.mi, i) in forced}),
                        st, bx, cands, coarsen_reach_m, counts,
                        # #610: a piece with NO part of its own (an atom of
                        # components the plan holds no part for) has no
                        # contact of its own either — its cluster membership
                        # is its source body's — so what it stands over is
                        # asked first; never for a 29q deck rider or a
                        # connector-length piece (a railway's rails ride the
                        # deck, not the terminal under the viaduct)
                        over=None if (_pids
                                      or any((st.mi, i) in _rides29q for i in src)
                                      or _fu.is_connector_length(bx, connector_span_m))
                        else (lambda _b=bx, _g=gboxes: _stands_over(_b, _g)))
                    if _f:
                        counts["bodies_bound_to_cluster_by_contact"] = \
                            counts.get("bodies_bound_to_cluster_by_contact", 0) + 1
                        over = [(cands[_f[0]],
                                 "RULINGS 2026-09-29q rides the cut connector's "
                                 "deck" if any((st.mi, i) in _rides29q
                                               for i in src)
                                 else "§16c (7) bound by contact into "
                                 "the unit's rigid cluster")]
                    else:
                        over = _pc.carriers_for(
                            _pids,
                            bx, cands, adj, _pc.foot_boxes(gboxes),
                            tol_m=split_tol_m,
                            refusals=refused,
                            # §16b (3): the ground under the CARRIED PIECE — read
                            # only if the search falls back past "stands over"
                            # §16c (2): THE CONTACT GROUND, not the footprint's
                            # median (a 1 km deck slab's median ground is the
                            # underpass floor 15 m below its piers, 12d)
                            carried_ground=lambda _b=bx, _g=gboxes, _gr=grp: (
                                _pc.contact_ground(surface, st.raw, _gr, _g, _b,
                                                   _near_all(_b))),
                            base_y=min((q[2] for i in grp for q in st.raw[i][6]),
                                       default=None),
                            # §16d (2): the NEAREST-footed fallback is capped
                            solid_cands=_solid, index=_index,
                            reach_m=coarsen_reach_m,
                            not_carriers=_cut29q)            # 30m
                if _gc is None and not any((st.mi, i) in _rides29q for i in src):
                    over = _own_carriers(over, _pids)           # one-seat A1
                # #1908: a free column a fallback alone would carry has
                # no carrier: nothing it stands on answered
                if (over and len(grp) == 1 and (ui, st.mi, grp[0]) in _cols
                        and _fcol.fallback_only(over)):
                    over = []
                # owner RULINGS 2026-10-03e (#290): a piece of a unit's
                # VIADUCT — authored in the deck's own placement frame and
                # standing on the deck's authored surface (or at its edge,
                # ``_deck_rider``) — rides the deck, whatever else the
                # search found to rest on (a sidewalk beside the ramp)
                if _viaducts and over:
                    _vd = _viaduct_carrier(st, grp, ui, cands, staged)
                    if _vd is not None:
                        over = [_vd]
                if not over:
                    # §16 (3): no carrier the law will accept — the body
                    # anchors on the ground under its OWN footprint with
                    # its authored y kept, never dropped from the plan
                    # (before §16 it was silently left out of every file).
                    # §16b (2): a PIECE with no carrier takes its own
                    # ground, footless placement or not — where §14 (1)
                    # asked once for the whole placement, the pieces are
                    # asked one at a time, and a piece nothing carries
                    # must still be written (pass 4's whole-placement
                    # branch remains for the placement NOTHING carries).
                    # issue #127: ...unless it is WELDED to a body that
                    # has one — asked after every member has searched
                    _no_carrier.append((st, list(grp), _pids, bx))
                    continue
                _ride(st, grp, over)
        _wc = welded_carriers([t[2] for t in _no_carrier], _placed,
                              unit_pairs.get(ui, ()))
        for ti, (st, grp, _pids, _bx) in enumerate(_no_carrier):
            if ti in _wc and _own_carriers([_wc[ti]], _pids):
                counts["footless_rides_weld"] = \
                    counts.get("footless_rides_weld", 0) + 1
                _ride(st, grp, [_wc[ti]])
                continue
            st.own_ground.append(grp)
        for st in staged:
            # §9 on the own-ground pieces of a placement of free lines only:
            # one file per canopy card hung X-Plane (``own_ground_coarsen``)
            if len(st.own_ground) > 1 and st.m.parts and st.m.parts[0].pid in _all_free:
                st.own_ground = _ogc.coarsen_own_ground(
                    st.own_ground, lambda g, _s=st: _pc.ground_under(
                        surface, _pc.foot_boxes([b for i in g for b in _s.part_boxes[i]]),
                        _pc.hull_of(b for i in g for b in _s.part_boxes[i])),
                    st.boxes, split_tol_m, coarsen_reach_m)
            st.carried = _pc.merge_rides(_rides_of.get(st.mi, {}), by_key,
                                         split_tol_m, st.boxes,
                                         coarsen_reach_m,
                                         [r[7] for r in st.raw])

        # ── PASS 4: the cut, carriers first ──────────────────────────
        by_mi = {st.mi: st for st in staged}
        # #2112: a frame whose deck is in disjoint plates is cut by plate
        _plates = _dpl.frame_plates([st.m for st in staged], rigid_reach_m, counts)
        # #2077: a roof resting on a terrain-carried body takes its seat
        _terrain_u = _tb.with_hosts(_terrain, _own_ground_bodies(staged, u))
        # owner RULINGS 2026-10-22b (#1214): a frame the law seats on our
        # ground by its FEET moves as one and keeps no authored lift
        footed_frame = any(not st.footless for st in staged)
        # owner RULINGS 2026-10-22c/f (#1214): an OPEN STRUCTURE's frame
        # (every member a deck or a deck candidate: a bridge, a canopy)
        # moves as ONE rigid group
        # #2065 A2: plate_kind "free" IS the class decision -- a frame
        # holding a free deck asks neither class A nor the refused bridge;
        # ``free_bridge_seat`` is the last writer of its bodies
        _has_free = any(_free_member(st.m) for st in staged)
        airside = None if _has_free else _airside_frame(
            staged, decks, surface, counts, abutment_step_m, tuple(u.anchor), _cut_ids)
        # owner RULINGS 2026-10-27c with 10-22c/d (#1471): a BRIDGE frame
        # class A refuses (no taxiway or apron pavement across its deck)
        # still moves as one, at its deck's own zero, the deck cut first
        bridge = (None if airside is not None or _has_free
                  else _refused_bridge(staged, decks, surface))
        # owner RULINGS 2026-10-22m (class B): a frame that IS a free-standing
        # bridge — its deck plus the piers and rails no building shares —
        # seats each deck flush at the end nearer its ground, its bodies
        # with it (``free_bridge_seat``)
        # a frame holding a pack cut's own object keeps the cut's seats (#1883)
        free = ({} if airside is not None or bridge is not None
                or any(str(getattr(st.m, "id", "")) in _cut_ids
                       or str(getattr(st.m, "id", "")) in _floor_zero for st in staged) else
                _free_bridge_zeros(staged, surface, origin=tuple(u.anchor),
                                   agl_m=float(u.agl_m or 0.0), step_m=abutment_step_m,
                                   walk_max_m=abutment_walk_max_m,
                                   level_tol_m=split_tol_m, counts=counts))
        _bz: list[float] = []
        # #2188: a bridge frame over a bore is level with its portals' tops
        _portal = (_ens.frame_seat([st.m for st in staged], _entr)
                   if bridge is not None else None)
        # #1883: what stands on a deck seated over the pack's cut rides that
        # seat (``cut_deck_seat.cut_seats``, read before the deck is cut)
        _seats = (_cds.cut_seats(bridge.m, getattr(bridge.m, "origin", None) or tuple(u.anchor),
                                 surface, _cuts, abutment_step_m, deck_on_fraction)
                  if bridge is not None and _cuts else [])

        def _one_bridge(r, mm, _b=bridge, _z=_bz, _s=_seats, _p=_portal):
            if _b is None or getattr(mm, "id", "") in _floor_zero:
                return r
            # owner 2026-11-05 §0.5: the cut a seated deck frames rides it
            fz = _cds.framed_zero(getattr(mm, "id", ""), _s,
                                  getattr(plan, "authored_seats", ()) or ())
            if fz is not None:
                r = _at_zero(r, mm, fz[0], _functools.partial(_rides_frame, fz[2],
                                                               deck_on_fraction),
                             f"the cut the deck seated over it frames, at {fz[0]:.2f} "
                             f"(owner 2026-11-05 §0.5; residual to its floor's frame "
                             f"{fz[1]:+.2f} m)")
            for zero in sorted({z for b in r.bodies
                                if (z := _cds.seat_under(b, _s, deck_on_fraction)) is not None}):
                r = _at_zero(r, mm, zero,
                             lambda b, _q=zero: _cds.seat_under(b, _s, deck_on_fraction) == _q,
                             f"on the deck seated over the pack's cut at {zero:.2f} (#1883)")
            if not _z:
                # a deck body seated over the pack's own cut (26d) keeps its
                # seat and states no frame zero (``cut_deck_seat.seated``)
                z = _p if _p is not None else (
                    _open_zero([b for b in r.bodies if not _cds.seated(b)])
                    if mm is _b.m else None)
                if z is None:
                    return r
                _z.append(z)
                counts["refused_bridge_frames"] = counts.get("refused_bridge_frames", 0) + 1
            at = "its portals' entrance seat" if _p is not None else "its deck's zero"
            return _frame_zero(r, mm, _z[0],
                               f"one bridge frame at {at} {_z[0]:.2f} "
                               "(RULINGS 2026-10-22c/d; 2026-10-27c: no taxiway across it)",
                               keep=_functools.partial(_keeps_seat, None if fz is None
                                                       else fz[2], deck_on_fraction, _s))

        # owner RULINGS 2026-10-26d (#1331): outside a class-A frame, a
        # pack deck body over the pack's own cut sits flush with what it
        # carries (``cut_deck_seat``); #1883 r3 B1/B2: a deck placement of a
        # pack cut's frame — its bodies at the frame's zero, its deck pieces
        # flush with what they carry, whatever the frame reads as
        def _cut_decks(r, mm, _u=u, _air=airside):
            r = _ens.seat_faces(r, mm, _entr, _at_zero)
            fz = _floor_zero.get(getattr(mm, "id", ""))
            if fz is not None:
                r = _at_zero(r, mm, fz, _unseated,
                             f"the pack cut's frame zero {fz:.2f} (#1883 r3 B1)")
                if _cuts and str(getattr(mm, "deck_kind", "") or "") != "flag":
                    r = _rides_frame_decks(r, mm, _frame_seats())
            if (_air is not None and fz is None) or not _cuts:
                return r
            return _cds.seat_cut_decks(r, mm, getattr(mm, "origin", None) or tuple(_u.anchor),
                                       surface, _cuts, abutment_step_m,
                                       deck_on_fraction, counts)
        open_frame = bool(u.members) and all(
            str(getattr(x, "deck_kind", "") or "") in _OPEN_KINDS
            for x in u.members)
        _gate = ("open_frame" if open_frame else "airside_deck" if airside
                 else "bridge" if bridge else "free_bridge" if free
                 else "terrain_adapted" if any(x.id in _az for x in u.members) else "")
        if _gate:
            _gated[str(u.id)] = _gate
        if _pit_join is not None and _gw:
            _pit_join(u, _gw, {}, _pit_shifts)
        _bridge_frame = bool(airside or bridge or free)

        def _own_class(b, mm, _brf=_bridge_frame) -> str:
            """spec one-seat A1: the declared class (``one_zero.CLASSES``) a
            GROUPED body keeps its own seat by, routed before the zero; ''
            for a body of no group or one the group zero seats."""
            r = _member_root(b, mm)
            if r is None:
                return ""
            if r in _decks or _file_root.get(getattr(b, "merged_into", "") or "") in _decks:
                return "long_connector"                  # 12-04c
            if _brf and not _plate_led(mm):
                return "bridge"                          # 12-04a (5)
            if (_plate_led(mm) or getattr(mm, "plate_kind", "") == _PORTAL_PLATE
                    or str(getattr(mm, "id", "")) in _floor_zero
                    or str(getattr(mm, "id", "")) in _cut_ids
                    or _ens.face_zero(b, mm, _entr) is not None or _cds.seated(b)):
                return "pit"                             # 12-04a (6)
            return "soft" if r in _soft_roots else ""    # 12-04a (6), 12-03d

        def _seat_chain(record, mm, st_, _brf=_bridge_frame, _air=airside,
                        _of=open_frame, _fr=free):
            """One record's seats; spec one-seat A1: its grouped bodies end
            at their group's ONE zero (``one_zero``), no guard, last; the
            own-ground weld after it moves none of them."""
            record = _airside_deck(record, mm, _air, counts)
            record = _rigid_open(record, mm, _of, _root_of, surface, _float_bar, counts)
            record = _free_bridge_seat(_one_bridge(_cut_decks(record, mm), mm), mm, _fr)
            if not _brf or _plate_led(mm):
                def _rt(b, _m=mm):
                    return None if _own_class(b, _m) else _member_root(b, _m)
                if _az.get(mm.id) is not None:
                    # #1726 first: a loose piece hangs in its shell's frame,
                    # the seat :func:`one_zero.first_seat` then reads
                    record = _loose_to(record, mm, _az[mm.id], _oz.TOL_M, counts)
                _oz.first_seat(record, _rt, _one, _gz1)
                record = _group_zero(record, mm, _gw, _gz1, counts, _oz.ANY_FRAME,
                                     tol_m=_oz.TOL_M, file_root=_file_root, decks=_decks,
                                     adapted_zero=_az.get(mm.id), surface=surface,
                                     gap_m=bind_ground_m, solo=_gz1_solo, led=_gz_led,
                                     root_of=_rt)
            if not (_of or _brf) or _plate_led(mm):
                record = _weld_own_ground(                               # #1146
                    record, mm, st_.cutter, counts, follow_own=_follow_own(mm),  # 12-03d
                    fixed=lambda b, _m=mm: _rigid(b, _m))
            return record

        def _tag_own(record, mm):
            """The grouped bodies routed by class marked as such (census)."""
            for cls in _oz.CLASSES:
                record = _oz.tagged(record, cls, lambda b, _c=cls, _m=mm: _own_class(b, _m) == _c,
                                    counts)
            return record

        def _rigid(b, mm) -> bool:
            """Is ``b`` at its group's one zero (a group the zero seats)?"""
            return _member_root(b, mm) in _one and not _own_class(b, mm)
        written_of: dict[int, bool] = {}
        # 14at: the FILE a carrier group was actually written as.  A
        # candidate's own ``resource`` is a body SLOT's id — it is
        # spelled in PASS 2, and pass 3 replaces anchors (the cluster
        # bind, the family bind), so the offset the carrier's file bakes
        # is not known until its bodies are formed HERE.  ``cut_order``
        # puts a carrier before whatever rides it, so this map is
        # populated by the time the carried body asks.
        file_of: dict[tuple[int, int], str] = {}
        # #2060 round 2 (14p (1)): the seat each carrier slot was written
        # with, beside its file -- what a body carried on it bakes too
        seat_of: dict[tuple[int, int], _t.Any] = {}
        # #708: the frames more than one body is written in, never tilted alone
        tilt_shared = _pst.shared_frames(staged)
        # stage 4 R2: a body of a group share of two or more objects is
        # never tilted, alone or as a frame
        _grouped = _functools.partial(_in_group_share, _gw, _gz1, _gz1_solo, _oz.ANY_FRAME)
        # 14p (1): ...but the whole frame tilts as one when gently enough
        frame_seats = _pst.frame_tilts(
            staged, u, surface, max_total_deg=seat_tilt_max_deg,
            frame_max_deg=frame_tilt_max_deg, foot_tol_m=split_tol_m,
            band_m=foot_band_m, counts=counts, shared=tilt_shared,
            grouped=_grouped)
        # #2060 r3 (T1): every carrier SLOT is formed -- grouped, deck-
        # seated, seat-tilted -- before any member is cut, so a rider cut
        # before its carrier (a member cycle, or downstream of one) reads
        # the seat its slot is formed with; the write refreshes it (R1)
        formed: dict[int, list] = {}
        slot_anchor: dict[tuple[int, int], _t.Any] = {}
        for st in staged:
            formed[st.mi] = _formed_bodies(
                st, u, decks, surface, counts, by_class, tilt_shared,
                frame_seats, deck_on_fraction=deck_on_fraction,
                deck_edge_m=deck_edge_m, deck_under_m=deck_under_m,
                seat_tilt_max_deg=seat_tilt_max_deg, split_tol_m=split_tol_m,
                foot_band_m=foot_band_m, grouped=_grouped)
            for _k, _b in enumerate(formed[st.mi]):
                seat_of[(st.mi, _k)] = _applied(_b)
                slot_anchor[(st.mi, _k)] = _b.anchor
        # T3: the carried bodies' slots, and the slots' written bodies
        rides: dict[tuple[int, int], tuple] = {}
        slot_written: dict[tuple[int, int], _t.Any] = {}
        unit_riders: list[tuple] = []
        deps = {st.mi: {c.member for _g, c, _w in st.carried
                        if c.member != st.mi} for st in staged}
        # 14p (3) (#709): a one-body CARRIER whose row is more than
        # authored_keep_tol_m off its anchor's zero is written at its anchor:
        # the rider takes the anchor's zero, and a row up to split_tol_m off
        # it parted them (the garage's roof 0.23 m)
        carriers = {c.member for st in staged for _g, c, _w in st.carried
                    if c.member != st.mi}
        order = _pc.cut_order(deps)
        if bridge is not None and not deps.get(bridge.mi):
            order = [bridge.mi] + [q for q in order if q != bridge.mi]

        def _vacated(record, st, grp_of, carrier_of=None, _u=u, _ir=_iso_raw):
            """§9a A1 §3.4 (3): the member's isolated shares swapped in,
            every anchor already elected (``isolated_seat.vacate``)."""
            return _iso_seat.vacate(record, st, _u, _ir.get(st.mi), grp_of,
                                    carrier_of or {}, step_m=motion_step_m,
                                    reach_m=coarsen_reach_m, counts=counts,
                                    by_class=by_class)
        for mi in order:
            st = by_mi[mi]
            m = st.m
            if st.footless and not st.carried and not st.own_ground:
                # §16 (3): no carrier the law accepts anywhere in this
                # unit — the placement is written at the GROUND UNDER ITS
                # OWN FOOTPRINT with its authored y kept, never left on
                # its unit's shared-datum row (§14 (1)'s
                # ``footless_no_carrier`` keep is superseded)
                counts["footless_no_carrier"] += 1
                body = _own_ground_file(st.raw, list(range(len(st.raw))), m, u,
                                        surface, 0, counts, by_class,
                                        st.part_boxes, st.bridge,
                                        st.geom_boxes, terrain=_terrain_u)
                body = _deck.deck_seat(body, u, m, decks,                # §49
                                       on_fraction=deck_on_fraction, edge_m=deck_edge_m,
                    surface=surface, under_m=deck_under_m,
                                       counts=counts)
                counts["bodies"] += 1
                record = Split(_index_of(m.id), m.id, m.resource,
                               m.authored_path, u.anchor[0], u.anchor[1],
                               m.heading_deg, (body,))
                before = len(splits)
                record = _seat_chain(record, m, st)
                record = _tag_own(record, m)
                record, landed = _lifted(record, rows, reseated, surface,
                                          authored_keep_tol_m, footed_frame,
                                          m, _clift)
                record = _on_tile(record, m)
                record, _v = _vacated(record, st,
                                      {body.body_id: range(len(st.raw))})
                record = _drawn(record, m, _plates)
                _cut_and_file(record, m, write, counts, splits, kept, whole,
                              landed=None if _v else landed,
                              always_write=True, tilted_whole=tilted_whole,
                              drape_comps=(drape or {}).get(m.id, frozenset()),
                              drape_law=drape_law, cut_log=_cut_log,
                              reanchor=_reanchor)
                written_of[mi] = len(splits) > before
                continue
            bodies = list(formed[mi])                      # T1
            # 14at: the GROUP bodies are this member's candidates, in
            # candidate order — what a body riding one of them is
            # ``merged_into``
            for _gi, _b in enumerate(bodies):
                file_of[(st.mi, _gi)] = _b.new_resource
            # §9a A1 §3.4: the raws behind each body, for ``vacate``
            _grp_of: dict[int, _t.Sequence[int]] = (
                {} if st.footless else dict(enumerate(st.groups)))
            _carrier_of: dict[int, tuple[int, int]] = {}
            for grp in st.own_ground:
                _grp_of[len(bodies)] = grp
                bodies.append(_deck.deck_seat(                          # §49
                    _own_ground_file(st.raw, grp, m, u, surface,
                                     len(bodies), counts, by_class,
                                     st.part_boxes, st.bridge,
                                     st.geom_boxes,
                                     column=(_cols.get((ui, st.mi, grp[0]))
                                             if len(grp) == 1 else None),
                                     terrain=_terrain_u),
                    u, m, decks, on_fraction=deck_on_fraction, edge_m=deck_edge_m,
                    surface=surface, under_m=deck_under_m, counts=counts))
            for grp, c, why in st.carried:
                cw = written_of.get(c.member, True)
                _grp_of[len(bodies)] = grp
                _carrier_of[len(bodies)] = (c.member, c.group)
                # 14p (1): a body carried on a frame that tilts as one
                # tilts with it -- its carrier's seat (#2060 r2), when it
                # touches the carrier (r3, T2)
                _att = _pst.attached(_pst.rider_boxes(st, grp), c)
                rides[(st.mi, len(bodies))] = (
                    (c.member, c.group), _att,
                    c.member != st.mi and c.member not in written_of)
                if not cw:
                    # 12-03b: the slot a rider of a kept carrier names
                    _kept_slots[(m.id, len(bodies))] = (by_mi[c.member].m.id, c.group)
                bodies.append(_pst.rider_seat(_carried_file(
                    st.raw, grp, m, u, c, why,
                    (file_of.get((c.member, c.group), c.resource) if cw
                     else by_mi[c.member].m.resource), cw,
                    len(bodies), counts, by_class, st.part_boxes, st.bridge,
                    st.geom_boxes), m, seat_of, (c.member, c.group), cw,
                    is_attached=_att, counts=counts))
            counts["bodies"] += len(bodies)
            record = Split(_index_of(m.id), m.id, m.resource, m.authored_path,
                           u.anchor[0], u.anchor[1], m.heading_deg, tuple(bodies))
            before = len(splits)
            if st.footless:
                # §16b (2): the placement is asked PER PIECE, so a
                # footless placement can be partly carried and partly on
                # its own ground — it counts as carried only where a
                # carrier was actually found
                if st.carried:
                    counts["footless_carried"] += 1
                else:
                    counts["footless_no_carrier"] += 1
                if not all(b.merged_into_written for b in bodies):
                    counts["footless_carrier_kept_whole"] = \
                        counts.get("footless_carrier_kept_whole", 0) + 1
                record = _seat_chain(record, m, st)
                record = _tag_own(record, m)
                record, landed = _lifted(record, rows, reseated, surface,
                                          authored_keep_tol_m, footed_frame,
                                          m, _clift)
                record = _on_tile(record, m)
                record, _v = _vacated(record, st, _grp_of, _carrier_of)
                record = _drawn(record, m, _plates)
                _cut_and_file(record, m, write, counts, splits, kept, whole,
                              landed=None if _v else landed,
                              always_write=True, tilted_whole=tilted_whole,
                              drape_comps=(drape or {}).get(m.id, frozenset()),
                              drape_law=drape_law, cut_log=_cut_log,
                              reanchor=_reanchor)
            else:
                # §14 (1)'s own sentence, read on the case §14 (3) creates.
                # A ONE-BODY placement is KEPT — its row untouched — and on a
                # SHARED-DATUM row that row is the datum: LEMD's unit:25 puts
                # 171 resources on one point, and 73 of the airport's 104
                # one-body keeps then drape more than 3 m (worst 31.0 m,
                # `Munoza-LEMD73`) from where their own anchor says their
                # zero is.  Binding bodies in plan makes MORE such
                # placements, so the keep is admitted only where the row and
                # the anchor read the SAME surface: otherwise the placement is
                # written at its anchor like any other body file.
                z_row = surface(u.anchor[0], u.anchor[1])
                # ... and never a body on a §16e DATUM
                off_row = _ar.keep_off_row(
                    z_row, bodies[0].anchor if bodies else None, split_tol_m)
                if off_row and len(bodies) < 2:
                    counts["one_body_off_row"] = counts.get("one_body_off_row", 0) + 1
                if (not off_row and len(bodies) < 2 and mi in carriers
                        and _ar.keep_off_row(z_row, bodies[0].anchor if bodies
                                             else None, authored_keep_tol_m)):
                    off_row = True
                    counts["one_body_carrier_written"] = \
                        counts.get("one_body_carrier_written", 0) + 1
                _pre = record
                record = _seat_chain(record, m, st)
                if record is not _pre:
                    # #1214 R3/R5: a body the group passes moved is never
                    # kept on its authored row (LFPG's one-body H4, H16,
                    # H18r stayed there)
                    off_row = True
                record = _tag_own(record, m)
                record, landed = _lifted(record, rows, reseated, surface,
                                          authored_keep_tol_m, footed_frame,
                                          m, _clift)
                record = _on_tile(record, m)
                # §9a A1 §3.4: an isolated share is WRITTEN at its own anchor
                record, _v = _vacated(record, st, _grp_of, _carrier_of)
                record = _drawn(record, m, _plates)
                _cut_and_file(record, m, write, counts, splits, kept, whole,
                              landed=None if _v else landed,
                              always_write=off_row or _v, tilted_whole=tilted_whole,
                              drape_comps=(drape or {}).get(m.id, frozenset()),
                              drape_law=drape_law, cut_log=_cut_log,
                              reanchor=_reanchor)
            written_of[mi] = len(splits) > before
            if written_of[mi]:
                # R1: a rider names the file its carrier was WRITTEN as
                for _b in splits[-1].bodies:
                    if (st.mi, _b.body_id) in file_of:
                        file_of[(st.mi, _b.body_id)] = _b.new_resource
                        seat_of[(st.mi, _b.body_id)] = _applied(_b)
                        slot_written[(st.mi, _b.body_id)] = _b
                    _ride = rides.get((st.mi, _b.body_id))
                    if _ride is not None:
                        unit_riders.append((_b, *_ride,
                                            slot_anchor.get(_ride[0])))
                    _r = _root_of(_b)
                    if _r:
                        _file_root[_b.new_resource] = _r
        # T3: the rider census, read once the whole unit is cut
        _pst.rider_census(unit_riders, slot_written, counts)
    for k, v in sorted(by_class.items()):
        counts[f"class_{k}"] = v
    # §16 (3): why a candidate was refused the carry — reported, never
    # silent (a refusal that nobody counts is a body quietly on its own
    # ground for a reason no report names)
    for k, v in sorted(refused.items()):
        counts[f"carrier_refused_{k}"] = v
    # RULINGS 2026-12-03b: a group partly kept is written whole -- every
    # kept piece of a written group cut and filed as written, before the
    # passes over the final bodies
    _forced = _wgroup.kept_in_written_groups(splits, whole, _root_of)
    if _forced:
        _ms = {m.id: m for u in plan.units for m in u.members}
        _n0 = len(splits)
        for rec in _wgroup.release(_forced, kept, whole, tilted_whole, counts):
            _cut_and_file(rec, _ms[rec.placement_id], write, counts, splits, kept,
                          whole, landed=False, always_write=True,
                          tilted_whole=tilted_whole, cut_log=_cut_log,
                          reanchor=_reanchor)
        splits = _wgroup.follow_carriers(splits, _n0, _kept_slots, counts)
    # spec one-seat A1: NOTHING AFTER THE ZERO -- every body at its group's
    # one zero (untagged, of a seated group) is fixed for the passes below
    _mem = {m.id: m for u in plan.units for m in u.members}
    _rigid_keys = frozenset(
        (str(r.placement_id), int(b.body_id)) for r in splits for b in r.bodies
        if r.placement_id in _mem and _member_root(b, _mem[r.placement_id]) in _one
        and not _oz.tag_of(b.anchor.reason))
    counts["one_zero_rigid_bodies"] = len(_rigid_keys)
    for _s in _one.values():                    # every source, the chain's included
        _k = f"one_zero_groups_{_s.source.split(':', 1)[0]}"
        counts[_k] = counts.get(_k, 0) + (_s.source == "first_seat")
    _touch: dict = {}
    if touch_seat is not None and splits:
        # #2110 R3 §1.1: ONE pass over the FINAL bodies
        from . import touch_seat as _ts
        splits, _touch = _ts.seat_touching(
            splits, plan, _gw, counts, law=touch_seat,
            fixed=_ts.Fixed(_gated, frozenset(_afloat), frozenset(_gz_led), _rigid_keys),
            cut_log=_cut_log, write=write, unit_seats=_unit_seats,
            surface=surface, band_m=foot_band_m)
    if deck_warp is not None and splits:
        # #2144 P2: ONE pass over the final bodies, after the touch pass
        from . import deck_profile as _dpf
        splits, _touch["deck_warp"] = _dpf.warp_decks(
            splits, plan, counts, law=deck_warp, surface=surface,
            cut_log=_cut_log, write=write, connectors=_touch.get("connectors", ()))
    if line_ribbon is not None and splits:
        # RULINGS 2026-12-01g: ONE pass over the final bodies, before the bar
        from . import line_bend as _lbend
        splits, _touch["line_bend"] = _lbend.bend_lines(
            splits, plan, counts, surface=surface, cut_log=_cut_log, write=write,
            law=_lbend.BendLaw(
                _lbend.FreeLaw(_lo.LineLaw(line_ratio, line_max_h, line_ribbon),
                               elevated_base_m, chain_min_height_m),
                split_tol_m, authored_keep_tol_m, foot_band_m))
    if split_bar is not None and splits:
        # RULINGS 2026-11-19j: ONE pass over the final bodies, last
        from . import split_bar as _sb
        splits, _touch["split_bar"] = _sb.keep_whole(
            splits, plan, counts, law=split_bar, surface=surface, cut_log=_cut_log,
            write=write, shared=set(_touch.get("shared_bodies", ())) | _rigid_keys,
            band_m=foot_band_m)
    if splits and split_tol_m > 0.0 and coarsen_reach_m > 0.0:
        # RULINGS 2026-12-03d: the soft bodies a placement still writes
        # apart join by §9, after every solid body is seated (``soft_join``)
        splits = _soft_join.join_soft(
            splits, plan, counts,
            soft=_softp | {
                q for q, g in _groups.items() if g == _fview.FREE},
            tol_m=split_tol_m, reach_m=coarsen_reach_m, cut_log=_cut_log,
            write=write, shared=_touch.get("shared_bodies", ()))
    return SplitSet(tuple(splits), tuple(kept), counts, tuple(whole),
                    tuple(_seats), tuple(tilted_whole),
                    plan_wide=_pw or {}, pit_shifts=_pit_shifts,
                    touch_table=_touch)




def _unit_roots(pids: _t.Iterable[int], plan_wide: _t.Mapping[int, tuple]) -> set[str]:
    """The connected units (§16g roots) the parts ``pids`` are seated in.
    Each seat is read once and its root through :func:`_root_of` (#412:
    10.5 M root spellings, 12 s of the HECA plan stage)."""
    out: set[str] = set()
    for q in pids:
        w = plan_wide.get(q)
        if w and w[0]:
            out.add(_root_of(w[0]))
    return out


#: :func:`open_frame_seat.unit_root` memoised — a pure function of the
#: unit id string, asked of the same few thousand ids millions of times
_root_of = _functools.lru_cache(maxsize=1 << 16)(_ofs_unit_root)


def _own_ground_bodies(staged: _t.Sequence[_t.Any], u: _t.Any) -> list[tuple]:
    """#2077: ``(parts, member, anchor, lift)`` of every body of the unit
    that pass 4 writes at its own ground (``_own_ground_file``): each
    member's ``own_ground`` pieces, and the whole of a footless member
    nothing carries."""
    out = []
    for st in staged:
        grps = list(st.own_ground)
        if st.footless and not st.carried and not st.own_ground:
            grps = [range(len(st.raw))]
        out.extend(([p for i in g for p in st.raw[i][0]], st.m, u.anchor,
                    getattr(u, "agl_m", 0.0)) for g in grps)
    return out


def _pit_joiner(plan: RebakePlan, zeros: dict, airside: dict, counts: dict
                ) -> "_t.Callable | None":
    """``(u, plan_wide, merged, shifts) -> None``: ``pit_frame.join_frame``
    over this plan's walled pits, its stands and the law's authored-crest
    band; ``None`` for a plan with no walled pit."""
    from ..law import Law
    from . import pit_frame as _pf
    from .airside_group_seat import stands_of
    pits = _pf.pits_of(getattr(plan, "authored_seats", ()) or ())
    if not pits:
        return None
    crest = float(Law.load().tables.structures.tunnel.object.authored_crest_max_m)
    stands = stands_of(plan)
    return lambda u, pw, merged, shifts: _pf.join_frame(
        u, pw, merged, zeros, airside, pits, crest, shifts, counts, stands)


def _row_of(record: Split, rows: "_t.Sequence | None") -> _t.Any:
    """The pack DSF row of this placement, or ``None`` — a row that is not
    this placement's resource is no witness."""
    if not rows or not 0 <= record.index < len(rows):
        return None
    row = rows[record.index]
    def_path = getattr(row, "def_path", record.resource)
    from .obj8 import same_resource
    if def_path != record.resource and not same_resource(
            def_path, record.resource, _pack_root_of(record)):
        return None
    return row


class _PidsOf(_t.NamedTuple):
    """A piece's part ids, asked of :func:`open_frame_seat.body_root`."""

    pids: frozenset


def _pack_root_of(record: Split) -> "str | None":
    """The pack folder a split's ``resource`` is relative to: its live
    authored file less that relative path (``pack_partition`` derives
    ``resource`` from exactly those two)."""
    from .pack import live_path_of
    live = _os.path.normpath(live_path_of(record.authored_path or ""))
    rel = _os.path.normpath(record.resource or "")
    if not rel or rel == "." or not live.endswith(_os.sep + rel):
        return None
    return live[:-len(rel)]


def _lifted(record: Split, rows: "_t.Sequence | None",
            reseated: _t.AbstractSet[int], surface: _ar.Surface,
            tol_m: float, footed_frame: bool, m: _t.Any = None,
            carrier_lifts: "_t.Mapping[str, float] | None" = None
            ) -> tuple[Split, "bool | None"]:
    """14g (1): every body of an ``OBJECT_AGL`` placement keeps the
    author's lift on its row (``authored_landing.body_lift`` decides
    which bodies do) — and 14g (3): does the placement land on its
    authored seat?  Returns ``(record, landed)``.

    AS AMENDED BY owner RULINGS 2026-10-22b (#1214): a placement the law
    RE-SEATS (it does not land) in a FOOTED frame keeps NO lift.  The seat
    already puts the frame's feet on OUR ground — a group seat from its
    walls, a pad, a datum or its own low-side foot — so the author's lift,
    his correction for another ground, would float the whole frame by it
    (KMCI's terminal, ``OBJECT_AGL`` +8.5 m, stood 8.5 m over its own
    apron, and the eight rim bodies the lift never reached stood 8.5 m
    under the rest of it).  Every body of the frame moves together, so
    the lift is dropped for all of them.  A frame with no footed member
    (a dock head, a beacon, clutter on a rack) keeps it: nothing in it
    reads our ground, and the lift is the only seat it has."""
    row = _row_of(record, rows)
    if row is None:
        return record, None
    from . import authored_landing as _al
    bodies = tuple(_dc.replace(b, lift_m=_al.body_lift(
        row, b.anchor, reseated=record.index in reseated))
        for b in record.bodies)
    record = _dc.replace(record, bodies=bodies)
    if carrier_lifts and m is not None:
        record = _carried_lift(record, m, carrier_lifts)
        bodies = record.bodies
    landed = _lands(record, rows, surface, tol_m)
    if footed_frame and not landed and any(b.lift_m for b in bodies):
        record = _dc.replace(record, bodies=tuple(
            _dc.replace(b, lift_m=0.0) for b in bodies))
    return record, landed


def _lands(record: Split, rows: "_t.Sequence | None", surface: _ar.Surface,
           tol_m: float) -> "bool | None":
    """14g (3) for one placement's bodies, read against ITS dump row
    (``authored_landing.lands_on_authored_seat``); ``None`` where there is
    no row to read it against (issue #1172: unknown is not "does not
    land")."""
    row = _row_of(record, rows)
    if row is None or tol_m <= 0.0:
        return None
    from . import authored_landing as _al
    return _al.lands_on_authored_seat(record.bodies, row, surface, tol_m)


def id_of(key: tuple[int, int]) -> int:
    return key[0] * 100_000 + key[1]


def _index_of(placement_id: str) -> int:
    """``dsf:obj2950`` -> 2950; ``-1`` when the id names no row of the dump
    being written (``dsf.row_of``: a neighbour tile's row, #1645)."""
    from .dsf import row_of
    tile, row = row_of(placement_id)
    if row is not None:
        return row if tile is None else -1
    digits = "".join(ch for ch in placement_id if ch.isdigit())
    return int(digits) if digits else -1


# ── the join with lane ``v2dsfagl`` (§2's model) ─────────────────────────

def _published_offset(b: Body) -> tuple[float, float, float]:
    """The offset the cut SUBTRACTED, in the member's frame: the anchor's,
    or for a stage-5 body whose file keeps the pristine ``y``
    (``Body.keeps_y``) its ``x, z`` and ``-zero_y`` -- so a reader adding
    it back to the written vertices reads the authored frame either way."""
    ox, oy, oz = b.anchor.offset
    if b.keeps_y():
        return (float(ox), -float(b.unbaked_zero_y or 0.0), float(oz))
    return (ox, oy, oz)


def to_placement_records(ss: SplitSet) -> tuple[tuple, tuple]:
    """This lane's :class:`SplitSet` as §2's own ``Split`` / ``Kept``
    records — ``model/placement.py``'s dataclasses, which lane
    ``v2dsfagl`` owns and the DSF writer consumes.

    The two halves meet HERE and only here: §4/§6 decide what the bodies
    are, where each anchor goes and what offset the vertices take; §3
    assigns the new ``OBJECT_DEF`` indices and writes the DSF.  Nothing in
    this function decides anything — a translation, so that neither lane
    grows a copy of the other's model."""
    from ..model import placement as _pm
    splits = tuple(_pm.Split(
        placement=_pm.PlacementRef(s.index, s.resource, s.lon, s.lat, s.heading),
        bodies=tuple(_pm.Body(
            body_id=f"b{b.body_id}", body_class=b.body_class,
            components=tuple(b.components),
            anchor=_pm.Anchor(b.anchor.lon, b.anchor.lat, s.heading),
            anchor_reason=b.anchor.reason, new_resource=b.new_resource,
            authored_offset=_published_offset(b),
            elevated_members=b.elevated_members, elevated=b.elevated,
            merged_into=b.merged_into, surface_z=b.anchor.surface_z,
            y_zero=b.anchor.y_zero, plan_box=b.plan_box,
            geom_box=b.geom_box, foot_boxes=b.foot_boxes, fill=b.fill,
            ground_off=b.ground_off, geom_pts=b.geom_pts,
            feet=len(b.feet), datum=bool(b.anchor.datum),
            bridge_of=b.bridge_of,
            family_of=b.anchor.family,
            # §16g (1): the FOOTPRINT UNIT, published apart from
            # ``family_of`` so a census can tell which law seated the
            # body — the same derivation ``placement_record.Body`` makes.
            # It was declared on the model and NEVER FILLED here, so
            # every product wrote ``unit_of: null`` while the unit law was
            # running (measured on the owner's 1.0.329 SPJC products).
            unit_of=(b.anchor.family
                     if str(b.anchor.reason).startswith(_fu.UNIT_REASON)
                     else ""),
            connector_of=b.anchor.connector_of,
            lift_m=b.lift_m, msl_z=b.msl_z,
            isolated_of=b.anchor.isolated, row_agl=b.row_agl()) for b in s.bodies))
        for s in ss.splits)
    kept = tuple(_pm.Kept(k.index, k.resource, k.reason, k.units, k.lat, k.lon,
                          k.zero_m) for k in ss.kept)
    return splits, kept
