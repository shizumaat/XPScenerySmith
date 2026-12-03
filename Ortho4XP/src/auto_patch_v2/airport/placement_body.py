"""THE BODIES OF ONE PLACEMENT (spec ``object-placement-spec.md`` §14 /
§14a / §16 / §16a / §16b; owner RULINGS 2026-09-11ai/aj/ap).

Where ``placement_cut`` divides geometry, this module DECIDES what a
member's raw bodies are: the segment cut's stations, §16b (1)'s prior
terrain cut on a body's own written triangles, §14a (1)'s basin arcs,
§14 (2)'s whole basin, §16 (2)'s parts-by-terrain groups and the
ε-contact triangle groups — each already CLASSED and ANCHORED (§6,
``_whole_body``).

It lives next door to ``placement_cut`` for the 1,000-line law only; the
two are one reading and every caller (and every twin) reads these names
as ``placement_cut``'s, which re-exports them.

NO LAW CONSTANT LIVES HERE.
"""
from __future__ import annotations

import typing as _t

from ..model.rebake import Member, Part, Unit
from . import anchor_rule as _ar
from . import basin_ring as _br
from . import placement_carrier as _pc
from . import bridge_family as _bf
from . import placement_family as _pf
from . import rebake_plan as _rbp
from .placement_carrier import is_elevated

if _t.TYPE_CHECKING:  # annotations only (PEP 563 is on)
    from .placement_record import Staged as _Staged

__all__ = ["_Raw", "_raw_bodies", "_whole_body", "isolated_raws"]


#: one member's raw bodies before coarsening: ``(parts, class, anchor,
#: feet, elevated, segment triangles, geometry samples, terrain ground)``
#: — the last two are §16b's: what the body WRITES, and the design
#: surface under it (its terrain group's own height).
_Raw = _t.Tuple[list, str, _ar.Anchor, tuple, bool, tuple, tuple,
                "float | None"]


def _raw_bodies(m: Member, u: Unit, gid_of: _t.Mapping[int, int],
                surface: _ar.Surface, pads: _t.Sequence[_ar.PadRing],
                rims: _t.Sequence[_ar.RimRing], counts: dict[str, int],
                *, split_tol_m: float, elevated_base_m: float,
                line_segment_m: float, line_stations_max: int,
                line_ratio: float, line_max_h: float,
                foot_band_m: float, coarsen_reach_m: float = 0.0,
                line_ribbon: _t.Any = None,
                contact_eps_m: float = 0.0,
                contact_pairs: _t.Sequence[tuple[int, int]] = (),
                rigid_reach_m: float = 0.0,
                abutment_step_m: float = 0.0,
                abutment_walk_max_m: float = 0.0,
                cutter: "_LineCutter | None" = None,
                deck_own_ground_m: float = 0.0,
                ride: "_ar.Datum | None" = None
                ) -> list[_Raw]:
    """One member's bodies, classed and anchored — the per-placement half,
    unchanged by §14 except that the basin's rim anchor is now wired
    (``anchor_rule``) and the segment cut still never touches an elevated
    body (§13 (1)).

    §16a (1): A CARRIED BODY IS NEVER CUT BY THE GROUND UNDER ITSELF.
    The body is classed and anchored WHOLE first; one that comes out
    ELEVATED or FOOTLESS leaves this function in one piece, and
    ``placement_plan``'s pass 3 cuts it against its CARRIER's terrain
    groups instead.  §16 (2)'s part and triangle cuts stay exactly as
    they were for a body that stands on the ground.

    §9a (#2063 round 3, A1 §3.4): an ISOLATED share changes nothing here —
    the raws are made from the full groups whatever the shares, so every
    pass elects as it would without them; the share's own raw is made
    beside (:func:`isolated_raws`).

    STAGE 3 (RULINGS 2026-12-02a V6): A BODY IS THE PLACEMENT x GROUP --
    the member's parts grouped by the footprint view's group id
    (``gid_of``: part id -> group id, :func:`footprint_view.plan_groups`);
    a free line, or a part the view left out, is a body of its own.  The
    ε-contact union and the cluster union that formed bodies here before
    are deleted; the terrain and basin cuts below are seat rules and stay.

    ``ride`` (#2086, ``deck_riders.frame_datum``): the datum of the deck
    this member rides (or is) in a frame of decks and the plateless family
    members riding them — one free-standing bridge (RULINGS 2026-10-22d /
    22m), so every member of it takes the one datum."""
    groups = _view_bodies(m, gid_of)
    parts_of_member = m.parts
    if cutter is None:
        cutter = _LineCutter(m, line_segment_m, line_stations_max, foot_band_m,
                             line_ratio, line_max_h, u.anchor[0], u.anchor[1],
                             line_ribbon=line_ribbon,
                             contact_eps_m=contact_eps_m,
                             contact_pairs=contact_pairs,
                             rigid_reach_m=rigid_reach_m)
    # §16e (5): A PARTLESS DECK MEMBER IS A BODY (Fable 2026-09-13;
    # RULINGS 2026-09-13v).  ``Bridge_04`` / ``Bridge_05``'s deck members
    # carry ``parts 0`` — the partition found no genuine solid in a
    # 0.14 m-thick deck plate — so no group formed, no body was made,
    # nothing was anchored and both stayed KEPT on their row at 6.43 m
    # against land at 3.96 (measured, lane ``v2othhdatums``).  It is the
    # §16 (1) POPULATION class, not a skip: the member's own declared
    # components ARE its body, and it anchors under §16e (2) like any
    # other deck.  Only a member the DATUM claims is admitted here — a
    # partless member with no datum has no height the law can put
    # anywhere and stays exactly as it was.
    if not parts_of_member and _ar.datum_of(m) is not None:
        parts_of_member = _declared_parts(m, cutter)
        if parts_of_member:
            counts["datum_partless_members_bodied"] = \
                counts.get("datum_partless_members_bodied", 0) + 1
            groups = [[p.pid for p in parts_of_member]]
    pid_of = {p.pid: p for p in parts_of_member}
    # ONE cutter per member: it holds the parsed OBJ8 and its components,
    # and §16a (1)'s carrier cut (pass 3) reads the same geometry.  Two
    # cutters meant two parses — 618 of OTHH's members parsed twice, 42 s
    # of ``solid_components`` in the plan stage, measured.
    raw: list[_Raw] = []
    # §14a (2): the mark is applied to whatever the group's branch
    # appended, at the top of the next turn — the branches all ``continue``
    floor_mark, n0 = "", 0
    for g in groups:
        if floor_mark:
            for _t_ in range(n0, len(raw)):
                raw[_t_] = _floor_member(raw[_t_], floor_mark)
            floor_mark = ""
        n0 = len(raw)
        parts = [pid_of[q] for q in g]
        base_min = min(p.base_y for p in parts)
        # §13 (1): the line-segment cut NEVER applies to an elevated body
        # — a 65 m tower part that happens to read line-shaped (LEMD's
        # `-ZNTWR`) is not a fence
        pieces = ([] if (elevated_base_m > 0.0 and base_min > elevated_base_m)
                  else cutter.segments(parts))
        if pieces:
            # 11f (2): the body IS the line, cut into its stations
            counts["line_bodies_segmented"] = \
                counts.get("line_bodies_segmented", 0) + 1
            counts["line_segments"] = counts.get("line_segments", 0) + len(pieces)
            # §16b (1) AND THE SEGMENT: measured and REPORTED (§16b
            # MEASURED).  Cutting each station again by the ground under
            # it took LEMD's fence and grass files 2,227 -> 7,722 for a
            # class the eye does not read — §10's station is already a
            # terrain reading every 100 m, at its own mid-foot — so the
            # station law stands and the segments' residual span is
            # reported by class instead.
            for si, (tris, feet) in enumerate(pieces):
                sa = segment_anchor(feet, surface, si, len(pieces))
                spts, _sp, sg = _geom_ground(cutter, parts, tris, surface)
                raw.append((parts, _ar.LINE_SEGMENT, sa, feet,
                            is_elevated(min(f[2] for f in feet), sa,
                                        elevated_base_m), tris, spts, sg))
            continue
        # §16 (2): EVERY BODY IS RE-CUT BY TERRAIN — the ε-contact body is
        # asked the same question §15 (2) asks a plan-overlap bond, one
        # level down, on its own parts.  A BASIN body is exempt for §14
        # (2)'s reason (the pit was cut TO the object, so its floor plate
        # standing 7 m under its rim is the authoring, not two bodies).
        # §14a: THE BASIN BODY FOLLOWS ITS RING.  Every body standing in
        # a basin ring is asked whether it FORMS the pit or merely STANDS
        # IN it (§14a (2)) — not only the ones 10ba's ``base_y < 0`` test
        # classes ``basin``, because the slab authored AT the rim inside
        # the pit is exactly the body that test misses and §14 (3)'s plan
        # overlap then binds into the pit's rim-anchored group (measured:
        # ``Ground-FSX-LEMD13``'s 5 x 18 m slab, the loose white one in
        # the garden).  A floor member reads NO ring from here on: the
        # class, the anchor and every cut below take the generic rule,
        # and its bind key holds it out of the pit's group.
        lowest0 = min(parts, key=lambda p: p.base_y)
        ring0 = _ar.ring_of_part(rims, lowest0.lat, lowest0.lon, lowest0.feet)
        is_basin = ring0 is not None and lowest0.base_y < 0.0
        rim0 = ring0 if is_basin else None
        arcs: tuple = ()
        # §14a (2) AMENDED (issue #528): a body STANDS in the pit only on
        # its FEET.  A footless group inside the ring (OTHH's 8-12 cm
        # fittings authored 3.2-5.0 m over the rim) has nothing to stand
        # on: it is CARRIED by the footed body of its unit it rides —
        # the shell, at the rim's zero and the authored offset (§14 (1),
        # §16a (1)) — never sent to the pit floor as its "own ground".
        if (ring0 is not None and _br.is_basin_ring(ring0.ref) and ring0.z
                and any(p.feet for p in parts)
                and _basin_floor_member(cutter, parts, ring0, split_tol_m)):
            counts["basin_floor_members"] = \
                counts.get("basin_floor_members", 0) + 1
            floor_mark = ring0.ref
            is_basin = False
            rim0 = None
        elif (is_basin and _br.is_basin_ring(rim0.ref) and rim0.z
              and getattr(m, "plate_kind", "") != "split_level"):
            # a SPLIT-LEVEL building is one frame on its lower floor's
            # datum (``anchor_rule.datum_of``): its pit's rim hugs its own
            # walls, and cut per rim arc each wall took the rim's zero --
            # KLAX Terminal_2 then stood its upper floor on the low side's
            # ground, a storey down
            arcs = _br.arcs_of(rim0.z, rim0.ring, split_tol_m,
                               line_stations_max)
        body_rims = rims if is_basin else ()
        # §16a (1): IS THIS BODY CARRIED?  Asked of the WHOLE body,
        # before any terrain cut — because a carried body's pieces are
        # its CARRIER's terrain groups, not its own ground's, and the
        # ground under a roof is exactly the reading §16a deletes.
        # §16b (1)/(4): WHAT THE FILE WILL CONTAIN.  A placement the plan
        # reads as ONE body is written as the WHOLE object (the writer
        # gives every triangle no body owns to the nearest one), so for
        # such a member the body's own written geometry is the file's own
        # triangles — not the parts the partition happened to record.
        own_tris = (cutter.all_tris() if len(groups) == 1 else ())
        whole0 = _whole_body(parts, m, u, surface, pads, body_rims, split_tol_m,
                             abutment_step_m, abutment_walk_max_m,
                             deck_own_ground_m, ride=ride)
        if is_elevated(base_min, whole0[1], elevated_base_m) or whole0[3]:
            # §16b (1): THE TERRAIN CUT IS PRIOR AND UNIVERSAL, and it is
            # read on the body's OWN WRITTEN TRIANGLES.  §16a (1) left a
            # carried body whole and cut it against its CARRIER — which
            # is right WITHIN a terrain group and wrong across one: a
            # roof-panel resource authored as one welded component over
            # 1 x 2 km of terminal (`green-TEJ3`) then rode ONE carrier
            # at ONE zero and read +10.74 / +16.22 m at the owner's two
            # sites (11ap).  So the body is first divided by the ground
            # under its own geometry; §16a (1)'s carrier cut then runs
            # inside each piece (``placement_plan._carrier_pieces``).
            # A BASIN body is exempt for §14 (2)'s reason.
            cpieces = ([] if (is_basin or split_tol_m <= 0.0
                              or _geom_span(cutter, parts, own_tris,
                                            surface)[1] <= split_tol_m)
                       else cutter.terrain_groups(parts, surface, split_tol_m,
                                                  line_stations_max,
                                                  by_ground=True,
                                                  tris_in=own_tris))
            if cpieces:
                counts["carried_bodies_cut_by_own_ground"] = \
                    counts.get("carried_bodies_cut_by_own_ground", 0) + 1
                counts["carried_own_ground_pieces"] = \
                    counts.get("carried_own_ground_pieces", 0) + len(cpieces)
                for tris, tpts in cpieces:
                    cpts, _cs, cg = _geom_ground(cutter, parts, tris, surface)
                    # ``tpts`` are the piece's own lowest vertices: its
                    # PLAN EXTENT (``box_of``) and nothing else — an
                    # elevated body's vertices are never feet (§13 (3)),
                    # and every reader excludes them by the flag below.
                    raw.append((list(parts), whole0[0], whole0[1], tuple(tpts),
                                True, tris, cpts, cg))
                continue
            counts["carried_bodies_uncut"] = \
                counts.get("carried_bodies_uncut", 0) + 1
            wpts, _ws, wg = _geom_ground(cutter, parts, own_tris, surface)
            raw.append((list(parts), whole0[0], whole0[1], whole0[2], True,
                        (), wpts, wg))
            continue
        # §14a (1): THE WALL IS CUT BY THE RING'S STATIONS.  The body's
        # WALL BAND — what stands at the ring — is cut into one piece per
        # ARC, each anchored at its arc's rim point and so at the apron's
        # own level there; the INTERIOR remainder (arc -1) keeps §14 (2)'s
        # single rim point, because the trench floor under it is one level
        # (§24 (2)) and a floor plate written per arc would step where the
        # terrain beneath it does not.
        arc_pieces, wall_arcs = (
            cutter.ring_arcs(parts, rim0, arcs, _br.WALL_BAND_M)
            if arcs and len(arcs) > 1 else ([], ()))
        for _k in wall_arcs:
            # §14a (4): this arc HAS a wall, whether or not a piece
            # survives the coarsening — the bar reads it either way
            counts[_br.wall_arc_key(rim0.ref, _k)] = 1
        if arc_pieces:
            counts["basin_bodies_arc_cut"] = \
                counts.get("basin_bodies_arc_cut", 0) + 1
            counts["basin_arc_pieces"] = \
                counts.get("basin_arc_pieces", 0) + len(arc_pieces)
            for k, tris, feet in arc_pieces:
                aa = _br.arc_anchor(k, arcs, whole0[1], rim0, surface)
                # §16b (4): the census reads the WRITTEN geometry — an arc
                # piece publishes its own samples like every other piece
                apts, _as, ag = _geom_ground(cutter, parts, tris, surface)
                raw.append((list(parts), _ar.BASIN, aa, feet, False, tris,
                            apts, ag))
            continue
        pieces_p = ([list(parts)] if is_basin
                    else _cut_parts_by_terrain(parts, surface, split_tol_m,
                                               coarsen_reach_m))
        if len(pieces_p) > 1:
            counts["bodies_re_cut_by_terrain"] = \
                counts.get("bodies_re_cut_by_terrain", 0) + 1
            counts["terrain_body_groups"] = \
                counts.get("terrain_body_groups", 0) + len(pieces_p)
        for parts in pieces_p:
            base_min = min(p.base_y for p in parts)
            lowest = min(parts, key=lambda p: p.base_y)
            # §6 on THIS piece, read at most ONCE: the gate below needs
            # the anchor it would take, and so does the fallback at the
            # bottom of the loop — but a piece the cuts divide needs
            # neither, and asking anyway put 68,721 anchor readings into
            # OTHH's stage.
            whole = whole0 if len(pieces_p) == 1 else None
            # §16 (2) BY FOOT (11ak (2)): IS THIS BODY MIS-ANCHORED ON
            # ITS OWN FEET?  Neither cut below can see that class — the
            # ground under the body barely moves and its FEET are
            # authored over metres of relief, so the anchor rule drops
            # the whole body to its low-side foot.  That is the body
            # §16a (2) refuses as a carrier (LEMD 117), and a refused
            # carrier is a body the roofs over it cannot ride.  The test
            # is the refusal's own (:func:`anchor_ground_off`), so one
            # reading decides both.
            # The test is §16a (2)'s OWN — the median of what this
            # body's feet say its zero is, against the zero its anchor
            # takes — so one reading decides both the cut and the
            # refusal.  A cheaper stand-in was tried and REFUTED: gated
            # on the feet's AUTHORED span alone the cut fired 195 times
            # instead of 615 and LEMD's refusal set came back at 100
            # rather than 21, because a body can be off its own feet
            # over ground that moves under it as well as over relief it
            # was authored with.
            off = None
            if not is_basin and any(p.feet for p in parts):
                if whole is None:
                    whole = _whole_body(parts, m, u, surface, pads, body_rims,
                                        split_tol_m, abutment_step_m,
                                        abutment_walk_max_m, deck_own_ground_m, ride=ride)
                off = _pc.anchor_ground_off(whole[1], whole[2], surface)
            foot_pieces = (cutter.foot_groups(parts, surface, split_tol_m,
                                              line_stations_max)
                           if (off is not None and split_tol_m > 0.0
                               and off > split_tol_m) else [])
            if foot_pieces:
                counts["bodies_re_cut_by_foot"] = \
                    counts.get("bodies_re_cut_by_foot", 0) + 1
                counts["terrain_foot_groups"] = \
                    counts.get("terrain_foot_groups", 0) + len(foot_pieces)
            # §16 (2) BY TRIANGLE: the part cut has nothing to divide in a
            # body authored as ONE welded component (LEMD's `green-TEJ3`,
            # a roof-panel resource over 1 x 2 km).  Where the ground
            # under the body's own parts still spans more than the
            # tolerance, the TRIANGLES are grouped by the ground under
            # them.  The pre-test is five samples; the cut itself only
            # runs on a body that fails it.
            # §16b (1): the pre-test is READ ON THE WRITTEN TRIANGLES
            # (:func:`_geom_span`), never on the parts' hull box — the
            # same reading the census makes, so a body the census calls
            # wider than its terrain group is a body this cut was asked
            # to divide.
            span = (0.0 if foot_pieces or is_basin or split_tol_m <= 0.0
                    else _geom_span(cutter, parts,
                                    own_tris if len(pieces_p) == 1 else (),
                                    surface)[1])
            # THE KEY IS THE INTENDED ZERO, not the raw ground — measured
            # and REPORTED (§16b MEASURED): read by ground this cut slices
            # a rigid footed solid wherever the terrain under it moves
            # 0.3 m (LEMD files 1,371 -> 5,891, a garage into 20 slices)
            # and STILL cannot reach the bar, because a body's atom is its
            # TRIANGLE and this pack authors slabs and ramps as four of
            # them spanning 6 m of fall.  A footed body reads its own
            # feet; the carried class §16b (1) names is cut by ground
            # above, where the body has no feet to read.
            # §16c (1): THE CUT READS THE SAME TRIANGLES THE PRE-TEST DID
            # — the body's OWN WRITTEN geometry (`own_tris`), not just
            # the components the plan's parts happen to name.  A member
            # the plan reads as ONE part is WRITTEN as the whole object
            # (§16b (1)), so a cut over the parts' components measured a
            # span it could not act on.
            tri_pieces = foot_pieces or (
                cutter.terrain_groups(parts, surface, split_tol_m,
                                      line_stations_max,
                                      tris_in=own_tris if len(pieces_p) == 1
                                      else ())
                if span > split_tol_m else [])
            if tri_pieces:
                if not foot_pieces:
                    counts["bodies_re_cut_by_triangle"] = \
                        counts.get("bodies_re_cut_by_triangle", 0) + 1
                    counts["terrain_triangle_groups"] = \
                        counts.get("terrain_triangle_groups", 0) + len(tri_pieces)
                for tris, tfeet in tri_pieces:
                    tlow = min(tfeet, key=lambda f: f[2])
                    tcls = _ar.classify_body(
                        skirted=m.skirted,
                        basin_member=False,
                        line=all(p.line for p in parts),
                        deck=m.deck_kind in ("flag", "signature"),
                        plate=m.plate_y is not None,
                        has_pad=_ar._pad_of(pads, tlow[0], tlow[1]) is not None)
                    tgeom = _ar.BodyGeometry(
                        ((tlow[0], tlow[1], tlow[2],
                          tuple((f[0], f[1], f[2]) for f in tfeet)),),
                        u.anchor[0], u.anchor[1])
                    ta = _ar.anchor_for(tcls, tgeom, surface, pads, body_rims,
                                        tol_m=split_tol_m,
                                        deck_own_ground_m=deck_own_ground_m,
                                        authored_agl_m=u.agl_m,        # #972
                                        datum=_member_datum(       # §16e
                                            m, u, ride, abutment_step_m,
                                            abutment_walk_max_m, split_tol_m))
                    # §16 (1): a triangle group of a body with no ground
                    # contact has none either (the VOR-marker class)
                    tfootless = (not any(p.feet for p in parts)
                                 and ta.body_class not in (_ar.BASIN,
                                                           _ar.PLATE_ONLY,
                                                           _ar.DECK))
                    tpts, _ts, tg = _geom_ground(cutter, parts, tris, surface)
                    raw.append((list(parts), ta.body_class, ta, tuple(tfeet),
                                is_elevated(tlow[2], ta, elevated_base_m)
                                or tfootless, tris, tpts, tg))
                continue
            if whole is None:
                whole = _whole_body(parts, m, u, surface, pads, body_rims,
                                    split_tol_m, abutment_step_m,
                                    abutment_walk_max_m, deck_own_ground_m, ride=ride)
            cls, a, feet, footless = whole
            gpts, _gs, gg = _geom_ground(
                cutter, parts, own_tris if len(pieces_p) == 1 else (), surface)
            raw.append((list(parts), a.body_class, a, feet,
                        is_elevated(base_min, a, elevated_base_m) or footless,
                        (), gpts, gg))
    if floor_mark:
        for _t_ in range(n0, len(raw)):
            raw[_t_] = _floor_member(raw[_t_], floor_mark)
    return raw


def isolated_raws(m: Member, isolated: _t.Mapping[int, _t.Any],
                  cutter: "_LineCutter", surface: _ar.Surface,
                  skip: _t.AbstractSet[str] = frozenset()) -> "dict[str, _Raw]":
    """§9a (#2063 round 3, A1 §3.4): ``share id -> its raw body`` for every
    isolated share of ``m`` (``isolated``: part id -> ``isolated_seat.
    Share``) not in ``skip``.  Made BESIDE today's raws, which no share
    strips: no pass reads these, and ``isolated_seat.vacate`` swaps them in
    for the raws they replace once every anchor is elected.  The share is
    ONE RIGID FRAME at its own anchor (its lowest contact feet) — neither
    terrain-cut, foot-cut nor triangle-cut, and never elevated (a wing sheet
    stands on the share's wheels).  A member whose every part is one
    share's samples its whole file (its own triangles are the body's,
    §16b (1))."""
    mine: dict[str, list] = {}
    for p in m.parts:
        s = isolated.get(p.pid)
        if s is not None and s.id not in skip:
            mine.setdefault(s.id, [s, []])[1].append(p)
    whole = len(mine) == 1 and sum(len(v[1]) for v in mine.values()) == len(m.parts)
    out: dict[str, _Raw] = {}
    for sid in sorted(mine):
        s, parts = mine[sid]
        feet = tuple((f[0], f[1], f[2]) for p in parts for f in p.feet)
        gpts, _gs, gg = _geom_ground(cutter, parts,
                                     cutter.all_tris() if whole else (), surface)
        out[sid] = (parts, s.anchor.body_class, s.anchor, feet, False, (), gpts, gg)
    return out


def _view_bodies(member: Member, gid_of: _t.Mapping[int, int]) -> list[list[int]]:
    """The member's parts grouped by view group (``_raw_bodies``' doc), in
    the plan's own part order; a free line or an unviewed part alone."""
    from .footprint_view import FREE
    out: dict[_t.Any, list[int]] = {}
    for p in member.parts:
        g = gid_of.get(p.pid, FREE)
        out.setdefault(("p", p.pid) if g == FREE else ("g", g), []).append(p.pid)
    return list(out.values())


def _declared_parts(m: Member, cutter: "_LineCutter") -> list[Part]:
    """§16e (5): the MODEL'S DECLARED BOUNDS as parts — one :class:`Part`
    per solid component of the authored file, for a member whose plan
    carries none.

    The partition's ``parts`` are the GENUINE solids; a deck plate
    0.14 m thick is refused by the thickness gate and the member reaches
    the placement path with an empty tuple.  Its file is not empty:
    ``Bridge_04`` publishes 54 solid triangles in ONE component and
    ``Bridge_05`` 18, both ``ATTR_hard_deck`` (which is why the deck
    signature flagged them at all).  Those components, read through the
    cutter that is already open on the file, are the body.

    The pids are NEGATIVE and derived from the placement's own DSF row,
    so they are unique across the pack and match no real pid: the
    contact / abutment graph speaks in plan pids and must record no edge
    for a part the plan never published.  ``feet`` is empty — a deck
    plate has no ground contact, which is exactly what §16e (2)'s datum
    is for."""
    if not cutter._read():                                   # noqa: SLF001
        return []
    row = 0
    tail = str(getattr(m, "id", "")).rsplit(":", 1)[-1]
    digits = "".join(ch for ch in tail if ch.isdigit())
    if digits:
        row = int(digits)
    out: list[Part] = []
    for ci, c in enumerate(cutter._comps):                   # noqa: SLF001
        tris = c.tris
        if tris is None or len(tris) == 0:
            continue
        lat0, lon0 = _bf._latlon(float(c.cx), float(c.cz),
                                 cutter.lat, cutter.lon, m.heading_deg)
        box = _declared_box(cutter, tris, m)
        # the UNMEMOISED reading, for ``bridge_family``'s own reason:
        # seeding ``anchor_rule``'s memo from a new call site moves every
        # later offset in the airport by microns
        ml, mo = _rbp._mpd(lat0)
        out.append(Part(pid=-(1 + row * 1000 + ci), comp=ci,
                        lat=lat0, lon=lon0, base_y=float(c.min_y),
                        area_m2=float(max(0.0, (box[2] - box[0]) * ml)
                                      * max(0.0, (box[3] - box[1]) * mo)),
                        box=box, feet=(), line=False))
    return out


def _declared_box(cutter: "_LineCutter", tris, m: Member
                  ) -> tuple[float, float, float, float]:
    """One component's plan box in ``(lat, lon)`` — the declared bounds
    §16e (5) names, read off the same vertices the cut will write."""
    import numpy as np
    v = cutter._geom.vertices                                # noqa: SLF001
    ids = np.unique(np.asarray(tris, dtype=np.int64).reshape(-1))
    ids = ids[ids < v.shape[0]]
    pts = [_bf._latlon(float(v[i, 0]), float(v[i, 2]), cutter.lat,
                       cutter.lon, m.heading_deg)
           for i in ids.tolist()]
    if not pts:
        return (cutter.lat, cutter.lon, cutter.lat, cutter.lon)
    return (min(q[0] for q in pts), min(q[1] for q in pts),
            max(q[0] for q in pts), max(q[1] for q in pts))


def _member_datum(m: Member, u: Unit, ride: "_ar.Datum | None", step_m: float,
                  walk_max_m: float, tol_m: float) -> "_ar.Datum | None":
    """§16e: the datum member ``m`` of unit ``u`` carries — its bridge's
    when it rides one (#2086, ``deck_riders``), else its own, with the deck
    top at each end line (``deck_riders.with_end_tops``, #2090)."""
    if ride is not None:
        return ride
    from .deck_riders import with_end_tops
    # #2090: the deck top AT each end line, as the pack stage predicted it
    # (``bridge_stack._kept_one``): a deck authored on a grade
    d = _ar.datum_of(m, abutment_step_m=step_m, abutment_walk_max_m=walk_max_m,
                     level_tol_m=tol_m, free_standing=_pf.frame_is_bridge(u))
    if d is None or len(d.ends) < 2:
        return d
    return with_end_tops(d, m, (float(u.anchor[0]), float(u.anchor[1])))


def _whole_body(parts: _t.Sequence[Part], m: Member, u: Unit,
                surface: _ar.Surface, pads: _t.Sequence[_ar.PadRing],
                rims: _t.Sequence[_ar.RimRing], split_tol_m: float,
                abutment_step_m: float = 0.0,
                abutment_walk_max_m: float = 0.0,
                deck_own_ground_m: float = 0.0,
                ride: "_ar.Datum | None" = None
                ) -> tuple[str, _ar.Anchor, tuple, bool]:
    """One set of parts CLASSED and ANCHORED as a body: ``(class, anchor,
    feet, footless)`` — §6's rule, read once.

    §16a (1) needs this answer BEFORE the terrain cut runs (a carried
    body is cut by its carrier, not by its own ground) and the cut's own
    pieces need it after, so it is one function rather than two readings
    of §6 in one file.

    §16 (1): A BODY WITH NO GROUND CONTACT AT ALL IS FOOTLESS.  The feet
    fallback gives a body with no part feet its parts' own positions so
    that it still has a box — read as FEET they would make a ground body
    out of geometry that never met the ground.  The resources §16 (1)
    admits are exactly that (no genuine solid, so the partition strips
    their feet), and one of them — a two-triangle VOR marker reaching
    50 m below its own zero — was offered to the carrier search as
    ground and read by the census as something to stand over.  The
    structure-seated classes are excluded: a plate, a deck and a basin
    member carry drape stations rather than feet, and another law
    governs their elevation (14.1 rule 4)."""
    lowest = min(parts, key=lambda p: p.base_y)
    cls = _ar.classify_body(
        skirted=m.skirted,
        basin_member=_rim_of(rims, lowest, lowest.base_y),
        line=all(p.line for p in parts),
        deck=m.deck_kind in ("flag", "signature"),
        plate=m.plate_y is not None,
        has_pad=_ar._pad_of(pads, lowest.lat, lowest.lon) is not None)
    geom = _ar.BodyGeometry(
        tuple((p.lat, p.lon, p.base_y,
               tuple((f[0], f[1], f[2]) for f in p.feet)) for p in parts),
        u.anchor[0], u.anchor[1],
        solids=(tuple((float(p.base_y) + float(p.height_m),
                       float(p.area_m2), _plan_box_span_m(p.box))
                      for p in parts)
                if any(float(p.height_m) > 0.0 for p in parts) else ()))
    a = _ar.anchor_for(cls, geom, surface, pads, rims, tol_m=split_tol_m,
                       deck_own_ground_m=deck_own_ground_m,       # 30g (3)
                       authored_agl_m=u.agl_m,                    # #972
                       datum=_member_datum(                      # §16e
                           m, u, ride, abutment_step_m,
                           abutment_walk_max_m, split_tol_m))
    feet = tuple((f[0], f[1], f[2]) for p in parts for f in p.feet) \
        or tuple((p.lat, p.lon, p.base_y) for p in parts)
    footless = (not any(p.feet for p in parts)
                and a.body_class not in (_ar.BASIN, _ar.PLATE_ONLY, _ar.DECK))
    return (cls, a, feet, footless)


# ── §16b (2) / §16a (1): the carrier targets and the carrier cut ─────────
# Moved here from ``placement_plan`` for the 1,000-line law (§16d's own
# growth): they MAKE raw bodies, which is this module's subject, and
# ``placement_cut`` re-exports them so every caller and every twin still
# reads them as that module's.

def _footless_targets(st: "_t.Any", tol_m: float
                      ) -> list[tuple[list[int], list[tuple]]]:
    """§16b (2): the carrier questions a FOOTLESS placement asks.

    §14 (1) asked ONE — a footbridge is a rigid span and a terminal roof
    a rigid plate, and two carriers would give its halves two zeros.
    §16b (1)'s cut has already divided the placement WHERE THE GROUND
    UNDER IT DIFFERS, so rigidity holds within a terrain group and the
    question is asked once per group: a span over one terrain is still
    one target, and LEMD's `green-TEJ3` — one welded roof-panel resource
    over 1 x 2 km — asks per piece and rides the roof each piece stands
    over."""
    groups: list[list[int]] = []
    levels: list[float | None] = []
    for i in range(len(st.raw)):
        g = st.raw[i][7] if len(st.raw[i]) > 7 else None
        for gi, lv in enumerate(levels):
            if (g is None) == (lv is None) and (
                    g is None or tol_m <= 0.0 or abs(float(g) - float(lv)) <= tol_m):
                groups[gi].append(i)
                break
        else:
            groups.append([i])
            levels.append(g)
    return [(g, [b for i in g for b in st.part_boxes[i]]) for g in groups]


def _carrier_pieces(st: "_Staged", grp: list[int],
                    over: _t.Sequence[tuple[_pc.Candidate, str]],
                    counts: dict[str, int], tol_m: float = 0.0
                    ) -> list[tuple[list[int], _pc.Candidate, str]]:
    """§16a (1): A CARRIED BODY IS CUT WHERE ITS CARRIER IS CUT.

    ``over`` is :func:`placement_carrier.carriers_for`'s ranked list of
    the carrier groups this body stands over.  With one of them the body
    is not cut at all (§14 (1)'s rigid span).  With several — a roof over
    walls the terrain re-cut into three groups, a roof over two buildings
    — the body's TRIANGLES are assigned to the carrier group each stands
    over and one piece is made per group, each riding that group's zero
    at the authored offset.  The ground under the carried body is never
    read: that was §16 (3)'s reading, and it put the garage pavilions
    −1.27 … +3.70 m against the slab they sit on.

    New pieces are appended to ``st.raw`` / ``st.boxes`` /
    ``st.part_boxes`` (the three parallel lists every later pass reads by
    index) and the source body's own index is left behind, referenced by
    nothing."""
    if len(over) < 2:
        return [(list(grp), over[0][0], over[0][1])]
    # §9 STILL RULES THE FILE: carriers standing at ONE zero (within
    # ``split_tol_m``) are one reading of the terrain, and cutting the
    # body against them would make pieces ``merge_rides`` puts straight
    # back into one file.  Dropping them before the cut changes no
    # answer and is most of the cut's cost at a FLAT airport — OTHH
    # asked for 3,869 cuts and needs 319 of them.
    if tol_m > 0.0:
        keep, zeros = [], []
        for c, why in over:
            z = (None if c.anchor.surface_z is None
                 else float(c.anchor.surface_z) - float(c.anchor.y_zero))
            if z is not None and any(abs(z - q) <= tol_m for q in zeros):
                continue
            keep.append((c, why))
            if z is not None:
                zeros.append(z)
        over = keep
        if len(over) < 2:
            return [(list(grp), over[0][0], over[0][1])]
    parts = [p for i in grp for p in st.raw[i][0]]
    # §16c (1): the cut reads the group's OWN written triangles — the
    # pieces a prior cut made, else everything this member's file will
    # contain; never only the components its parts happen to name
    gtris = (tuple(q for i in grp for q in (st.raw[i][5] or ()))
             or (st.cutter.all_tris() if len(st.raw) == 1 else ()))
    pieces = st.cutter.carrier_groups(parts, [c.part_boxes for c, _w in over],
                                      tris_in=gtris)
    if not pieces:
        return [(list(grp), over[0][0], over[0][1])]
    counts["carried_bodies_cut_by_carrier"] = \
        counts.get("carried_bodies_cut_by_carrier", 0) + 1
    counts["carrier_pieces"] = counts.get("carrier_pieces", 0) + len(pieces)
    senior = st.raw[max(grp, key=lambda i: len(st.raw[i][0]))]
    out: list[tuple[list[int], _pc.Candidate, str]] = []
    for k, tris, box in pieces:
        bi = len(st.raw)
        _pp, _sp, _gg = _geom_ground(st.cutter, parts, tris, st.surface)
        st.raw.append(([p for p in parts], senior[1], senior[2], (), True, tris,
                       _pp, _gg))
        st.boxes.append(box)
        st.part_boxes.append([box])
        # §16d (1): the piece's GEOM box is its own triangles' hull
        if st.geom_boxes is not None:
            st.geom_boxes.append(st.cutter.plan_box_of_tris(tris))
        if st.part_tops:              # §16c (4): the piece's own top
            st.part_tops.append(list(st.cutter.part_tops(
                [(parts, "", None, (), True, tris, (), None)])[0]))
        out.append(([bi], over[k][0], over[k][1]))
    return out



#: §16d (4): how many ATOMS one carried body is divided into before the
#: division is refused.  An AFFORDABILITY bound, measured and not a law —
#: exactly ``placement_atom.RIGID_REACH_COMPONENTS_MAX``'s reason: the
#: rule exists for a roof resource of a dozen plates over a dozen
#: buildings, and a clutter body publishing thousands of atoms would ask
#: thousands of carrier searches.  Over the bound the body keeps §16a
#: (1)'s single question.
CARRIED_ATOMS_MAX = 64

#: #1635: over :data:`CARRIED_ATOMS_MAX` the atoms are joined by PLAN
#: PROXIMITY, nearest first, at gaps ``reach / 2**k`` for ``k`` from this
#: down to 0 -- the finest grouping the bound admits (:func:`_near_atoms`)
NEAR_ATOM_HALVINGS = 6


def _near_atoms(boxes: "_t.Sequence[tuple]", bound: int, reach_m: float
                ) -> "list[list[int]] | None":
    """#1635: the atoms (their plan boxes ``boxes``) joined by plan
    proximity into at most ``bound`` groups -- at the smallest gap of the
    ladder ``reach_m / 2**k`` (:data:`NEAR_ATOM_HALVINGS`) whose single
    linkage leaves no more than ``bound`` -- as lists of atom indices;
    ``None`` where even ``reach_m`` leaves more.  Atoms farther apart than
    the gap are never one group, so a roof's pieces over one building and
    a lamp row's heads 600 m off ask apart (MEASURED LFLL: 92 atoms of
    ``OBJECTS_LY_27`` -- 62 roof pieces at 45.71398, 5.07600 and 16 lamp
    heads to 5.0831 -- asked ONE carrier question and the roof rode the
    lamps' group 1.48 m over its walls)."""
    if reach_m <= 0.0 or not boxes:
        return None
    import shapely
    from shapely.strtree import STRtree

    from ..geom.union_find import find_root
    lat0 = 0.5 * (min(b[0] for b in boxes) + max(b[2] for b in boxes))
    ml, mo = _ar._m_per_deg(lat0)
    geoms = shapely.box([b[1] * mo for b in boxes], [b[0] * ml for b in boxes],
                        [b[3] * mo for b in boxes], [b[2] * ml for b in boxes])
    tree = STRtree(geoms)
    for k in range(NEAR_ATOM_HALVINGS, -1, -1):
        gap = reach_m / (2 ** k)
        parent = list(range(len(boxes)))
        a, b = tree.query(geoms, predicate="dwithin", distance=gap)
        for i, j in zip(a.tolist(), b.tolist(), strict=True):
            ri, rj = find_root(parent, i), find_root(parent, j)
            if ri != rj:
                parent[max(ri, rj)] = min(ri, rj)
        groups: dict[int, list[int]] = {}
        for i in range(len(boxes)):
            groups.setdefault(find_root(parent, i), []).append(i)
        if len(groups) <= bound:
            return [groups[r] for r in sorted(groups)]
    return None


def _atom_targets(st: "_t.Any", grp: "list[int]",
                  reach_m: float = 0.0) -> "list[list[int]]":
    """§16d (4): ONE CARRIED TARGET PER ATOM (owner RULINGS 2026-09-13m).

    §14 (1) asked the carrier question once for a whole carried body and
    §16a (1) then cut the answer; a roof resource of twelve plates over
    twelve buildings is not one rigid thing, and at KCLT — where a native
    pack authors ONE MASTER MODEL PER MATERIAL — the six `001_ALB` roof
    bodies span 154-1,774 m over 3-12 components and were carried at ONE
    zero, floating +2.5 … +7.4 m over the walls beneath them (5,295
    bodies left uncut by their carrier against 3 cut).

    So the ATOM asks its own question.  The atom is §16c (1)'s, not the
    bare connected component: §16c (6)/(7) bind components of one
    resource that touch or come within the rigid reach into ONE body no
    cut may divide, and dividing them here would undo that law
    (``_comp_blocks`` is the one reading both take).

    Returns the target groups — ``[grp]`` unchanged where the body is one
    atom, is over the affordability bound, or publishes no triangles —
    else one appended raw body per atom, each carrying that atom's
    triangles and its own plan box."""
    cutter = getattr(st, "cutter", None)
    if cutter is None:
        return [grp]
    # A BODY NARROWER THAN THE REACH IS NOT ASKED.  §16a (1) already cuts
    # a carried body against the carrier groups the search returns; what
    # it cannot reach is the body so WIDE that the search answers for the
    # whole of it with one carrier — KCLT's roof plates span 154-1,774 m.
    # An affordability bound, measured: unarmed, the per-atom search took
    # the LEMD plan stage 17.8 -> 28.2 s for bodies whose atoms all stand
    # over the same thing anyway.
    if reach_m > 0.0:
        bx = _pc.hull_of(b for i in grp for b in st.part_boxes[i])
        if bx is not None and _plan_box_span_m(bx) <= reach_m:
            return [grp]
    # EVERY TRIANGLE THE FILE WILL CONTAIN, both ways a raw body names
    # them: a cut piece carries its own ``tris``, and a raw the cut never
    # touched names its parts' whole COMPONENTS.  Reading only the first
    # where a group holds both DROPS the rest — measured at KCLT, 9
    # placements left 990-3,280 triangles claimed by no body, which
    # ``obj8_split`` then handed to the nearest one (`001_ALB__b32`'s
    # file reached 207 m outside its own box).
    tris = tuple(q for i in grp for q in (st.raw[i][5] or ()))
    rest = [p for i in grp if not st.raw[i][5] for p in st.raw[i][0]]
    if rest:
        tris = tris + cutter.part_tris(rest)
    if not tris:
        return [grp]
    blocks = cutter._comp_blocks(tris)
    if len(blocks) > CARRIED_ATOMS_MAX:
        # #1635: over the bound, the atoms NEAREST each other ask together
        # -- never the whole body at one zero
        near = _near_atoms([cutter.plan_box_of_tris(tuple(tris[j] for j in blk))
                            for blk in blocks], CARRIED_ATOMS_MAX, reach_m)
        if near is None:
            return [grp]
        blocks = [[j for i in g for j in blocks[i]] for g in near]
    if len(blocks) < 2:
        return [grp]
    parts = [p for i in grp for p in st.raw[i][0]]
    senior = st.raw[max(grp, key=lambda i: len(st.raw[i][0]))]
    # THE ATOM'S OWN PARTS, not the group's.  The parts a piece carries
    # are what §15's CONTACT fallback reads as its neighbours, and handing
    # every piece the whole body's pids makes every piece abut whatever
    # any of them abuts — besides costing the search the whole product.
    comp_of = cutter.comp_of(tris)
    out: list[list[int]] = []
    for blk in blocks:
        bt = tuple(tris[j] for j in blk)
        box = cutter.plan_box_of_tris(bt)
        if not box:
            continue
        cset = {comp_of[j] for j in blk if comp_of[j] >= 0}
        # #610: an atom made only of components the plan holds no part
        # for (a roof plane is no welded solid) has NO parts — never the
        # whole group's.  Handed the group's pids it inherited every part
        # it does not contain: KCLT's roof over `005_ALB` b0 carried the
        # pids of the `007_ALB` roofs 40 m away, and so their contacts and
        # their §16g unit (fu:3:58's contents, 7.2 m up).
        bp = [p for p in parts if p.comp in cset]
        bi = len(st.raw)
        _pp, _sp, _gg = _geom_ground(cutter, bp, bt, st.surface)
        st.raw.append((bp, senior[1], senior[2], (), True,
                       bt, _pp, _gg))
        st.boxes.append(box)
        st.part_boxes.append([box])
        if st.geom_boxes is not None:
            st.geom_boxes.append(box)
        if st.part_tops:
            st.part_tops.append(list(cutter.part_tops(
                [(bp, "", None, (), True, bt, (), None)])[0]))
        out.append([bi])
    return out or [grp]


def _plan_box_span_m(box: "tuple[float, float, float, float]") -> float:
    """The longer side of a plan box in metres."""
    ml, mo = _ar._m_per_deg(0.5 * (box[0] + box[2]))
    return max((box[2] - box[0]) * ml, (box[3] - box[1]) * mo)


# ── the cut this module decides over (``placement_cut``) ─────────────────
# LAST, not at the top (issue #341): ``placement_cut`` re-exports this
# module's names from ITS tail, so each side must have defined its own
# before it asks the other — whichever is imported first.  Every name
# below is read inside a function body only.
from .placement_cut import (_basin_floor_member,  # noqa: E402
                            _cut_parts_by_terrain, _floor_member,
                            _geom_ground, _geom_span, _LineCutter,
                            _part_zero, _plan_span_m, _rim_of,
                            segment_anchor)
