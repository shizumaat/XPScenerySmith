"""ONE ZERO PER CONNECTED GROUP (owner RULINGS 2026-10-22c/f, 2026-10-22o;
#1214 round 3, R5).

Owner, 2026-10-23T01:10:51Z (22o): "connected objects stay as one group,
even if parts end up under ground ... we only split and seat separately,
objects that are clearly at least a couple meters apart with no above
ground connecting shape, so bridges, road decks, etc. that touch or even
come within a meter of a building must always move together with that
building."

THE GROUP IS THE FOOTPRINT VIEW'S (owner RULINGS 2026-12-02a, stage 2):
the airport seen from underneath, its objects joined by anything but a free
line (``footprint_view``); the object stage reads it as ``part id -> (group
root, plan-wide zero)`` (``footprint_view.group_seats``).  No join is made
here: the §16g roots' merges by plan box, by unchained parts and by pad
level, and the plan-box fallback of a body with no part in a group, are
gone with it.

Two passes, both applied to one placement's record after its bodies are
formed and before the lift and the cut:

* :func:`rigid_open` — an OPEN frame (every member a deck or a deck
  candidate: a bridge, a canopy) takes ONE zero per group: the deck datum
  where a body carries it, else the lowest (10-22c: no support floats).
* :func:`group_zero` — every body whose parts belong to one GROUP takes
  that group's one zero in its frame — basin rims, line segments, viaduct
  spans, decks, garage connectors alike; no per-pass datum for a group
  member.  The zero is the rules' in force (:func:`root_zeros`: the
  airside floor, else the median of the plan-wide zeros over its parts);
  a body in no group keeps its own seat.

Each re-anchored body's file is renamed for what it now bakes (R1,
``placement_file.named_body``).
"""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

from .adapted_riders import ADAPTED_SRC, ADAPTED_ZERO_REASON
from .cut_portal_seat import CUT_BRIDGE_PLATE

__all__ = ["OPEN_KINDS", "rigid_open", "open_zero", "frame_zero", "unit_root",
           "frame_lifts", "carried_lift",
           "group_key", "root_zeros", "body_root",
           "group_zero",
           "GROUP_REASON", "at_zero", "walled_lead", "walled_unit_zero", "UNIT_FREE_PLATES",
           "plate_led",
           "WALLED_SRC",
           "TOUCH_M"]

#: the deck verdicts that make a member an OPEN structure — a deck
#: (``flag`` / ``signature``) or a plate the signature pass could not prove
#: spans anything (``candidate``: a bridge with no mapped way, a canopy)
OPEN_KINDS = frozenset({"flag", "signature", "candidate"})

#: the reason prefix :func:`group_zero` writes
GROUP_REASON = "one connected group"


def rigid_open(record: _t.Any, m: _t.Any, open_frame: bool,
               root_of: "_t.Callable[[_t.Any], str | None]" = lambda b: None,
               surface: _t.Any = None, float_bar: "tuple[float, float] | None" = None,
               counts: "dict | None" = None) -> _t.Any:
    """Owner RULINGS 2026-10-22c (#1214): "prioritize the canopy or bridge
    deck, and that the pillars or supports stay attached, then seating the
    whole unit so no pillars are floating" — and 10-22f: "they should
    always move as a group".  Every body of a placement in an OPEN frame
    takes ONE zero per GROUP: the deck's datum where a body carries it, else
    the LOWEST of the bodies' own zeros, so no support floats.  A body whose
    seat tilt is baked into its vertices leaves the placement as it was.

    THE GROUP IS THE FOOTPRINT VIEW'S (owner RULINGS 2026-12-02a, stage 2;
    #1599, 22o): one placement may hold many structures — KATL's
    ``techo1.obj`` is 51 roofs over 600 m, each on its own hall — so the
    one zero is taken per set of bodies ``root_of`` puts in one group
    (:func:`body_root`); a body in no group is a set of its own, and a set
    holding a body its building carries rests on that building.

    THE Q5 GUARD (RULINGS 2026-12-02a Q5): a body the one zero would RAISE
    so that a standing part of it floats over the bar (``float_bar`` on
    ``surface``, :func:`group_zero`'s) keeps its seat, counted
    ``rigid_open_kept_afloat``; and a group's one zero -- moved or as it
    stands -- is never over its bodies' :func:`_floor` (W3: a rigid row
    over a ground step goes down, under the ground is accepted, 22o),
    counted ``rigid_open_floored``."""
    bodies = record.bodies
    if not open_frame:
        return record
    if any(getattr(b.seat, "applied", False) for b in bodies if b.seat is not None):
        return record
    armed = float_bar is not None and surface is not None
    sets: dict[_t.Any, list[_t.Any]] = {}
    for b in bodies:
        r = root_of(b)
        sets.setdefault(r if r else id(b), []).append(b)
    out = record
    for key, group in sets.items():
        zs = [float(b.anchor.surface_z) - float(b.anchor.y_zero) for b in group
              if b.anchor.surface_z is not None]
        if not zs:
            continue
        target = (_set_zero(group) if len(zs) >= 2 and max(zs) - min(zs) > 0.05
                  else None)
        if armed and isinstance(key, str):
            # Q5: the set's one zero floats no standing part of it (W3 under
            # the ground is accepted, 22o)
            fl = [f for f in (_floor(b, m, surface, *float_bar) for b in group
                              if b.anchor.surface_z is not None) if f is not None]
            top = max(zs) if target is None else target
            if fl and min(fl) < top - 1e-6:
                target = min(fl)
                _count(counts if counts is not None else {}, "rigid_open_floored", 1)
        if target is None:
            continue
        ids = {id(b) for b in group}
        if armed:
            held = {id(b) for b in group if b.anchor.surface_z is not None
                    and _floats(b, m, target, surface, *float_bar)}
            ids -= held
            if counts is not None:
                _count(counts, "rigid_open_kept_afloat", len(held))
        out = _at_zero(out, m, target, lambda b, _i=ids: id(b) in _i,
                       f"one rigid open structure at {target:.2f} (RULINGS 2026-10-22c)")
    return out


def _set_zero(group: _t.Sequence[_t.Any]) -> "float | None":
    """One connected set's zero: :func:`open_zero`, except that a set
    holding a body CARRIED by a building unit (``merged_into``, and no
    deck datum) rests on that building (22o) — the lowest such zero."""
    if not any(b.anchor.datum for b in group if b.anchor.surface_z is not None):
        held = [float(b.anchor.surface_z) - float(b.anchor.y_zero) for b in group
                if b.anchor.surface_z is not None and getattr(b, "merged_into", "")]
        if held:
            return min(held)
    return open_zero(group)


def open_zero(bodies: _t.Sequence[_t.Any]) -> "float | None":
    """10-22c's one zero of an open structure's bodies: the deck's datum
    where a body carries it, else the LOWEST of their own zeros (no support
    floats); ``None`` with no seated body."""
    zs = [(float(b.anchor.surface_z) - float(b.anchor.y_zero), b) for b in bodies
          if b.anchor.surface_z is not None]
    if not zs:
        return None
    dat = [z for z, b in zs if b.anchor.datum]
    return dat[0] if dat else min(z for z, _b in zs)


def frame_zero(record: _t.Any, m: _t.Any, target: float, why: str,
               keep: "_t.Callable[[_t.Any], bool] | None" = None) -> _t.Any:
    """Every seated body of ``record`` not already at ``target`` re-anchored
    to it (10-22c/f: a bridge's frame moves as one), its file renamed; a
    body ``keep`` accepts keeps its own zero."""
    return _at_zero(record, m, target,
                    lambda b: (keep is None or not keep(b))
                    and abs(float(b.anchor.surface_z) - float(b.anchor.y_zero)
                            - target) > 1e-6, why)


def _at_zero(record: _t.Any, m: _t.Any, target: float,
             take: _t.Callable[[_t.Any], bool], why: str) -> _t.Any:
    from .placement_file import named_body
    out = []
    for b in record.bodies:
        a = b.anchor
        if a.surface_z is None or not take(b):
            out.append(b)
            continue
        y0 = float(a.surface_z) - target
        off = tuple(a.offset)
        a2 = _dc.replace(a, y_zero=y0, offset=(off[0], y0, off[2]),
                         reason=f"{why}; was: {a.reason}")
        out.append(named_body(m, b, anchor=a2))
    return _dc.replace(record, bodies=tuple(out))


#: the bodies ``take`` accepts at ``target`` (``placement_targets``' weld)
at_zero = _at_zero


def unit_root(uid: str) -> str:
    """The id of the connected unit a pad-level or block piece was cut
    from (``fu:16:6938/p2/b1`` -> ``fu:16:6938``; a seat's family spelling
    ``fu:16:6938/p2/b1@viaduct`` reads the same)."""
    return str(uid).split("/", 1)[0].split("@", 1)[0]


def group_key(root: str, frame: str) -> str:
    """The key of ONE frame's share of a connected unit (#1214 round 4):
    a connected unit chains several frames — separate authored objects,
    each placed by its author on HIS ground — and each frame takes its own
    zero in it; the terminal's pieces move as one, the tower beside it
    keeps its own ground (KMCI 1.0.418: the tower stood 3.5-4.4 m up on
    the terminal's plane)."""
    return f"{root}|{frame}"


def root_zeros(plan_wide: _t.Mapping[int, tuple], plan: _t.Any = None,
               surface: _t.Any = None, counts: "dict | None" = None,
               airside_out: "dict[str, tuple[float, int]] | None" = None,
               solo_out: "set[str] | None" = None
               ) -> dict[str, tuple[float, float]]:
    """:func:`group_key` ``-> (zero, the frame's lift)`` for every frame's
    share of every connected unit (``frame`` is the plan unit id; "" with
    no ``plan``), the zero being:

    * where the share TOUCHES AIRSIDE PAVEMENT (owner RULINGS 2026-10-22q),
      the airside floor — ``airside_group_seat.airside_zeros`` (needs
      ``plan`` and a ``surface`` carrying ``roles``);
    * else, for a frame chained into another frame's unit, its OWN GROUND
      (the low-side plane of ``ground - y`` over its feet,
      ``airside_group_seat.ground_plane``: the plan-wide datum is
      spelled in the unit's dominant frame, and put a tower beside KMCI's
      terminal 3.5-4.4 m up);
    * else the median of the plan-wide unit zeros
      (``footprint_seats.plan_wide_seats``: part id -> (unit, zero, ...))
      over its parts — round 3's reading, which for a unit touching
      airside let a central block over a road trench outvote the halls on
      the apron (LFPG T2, 1.0.418).

    ``solo_out``, when given, is filled with the keys whose parts all
    belong to ONE plan member (one authored placement): a share with no
    other object to stay together with (#2060, :func:`group_zero`)."""
    frame_of: dict[int, tuple[str, float]] = {}
    member_of: dict[int, str] = {}
    if plan is not None:
        frame_of = {p.pid: (str(u.id), float(getattr(u, "agl_m", 0.0) or 0.0))
                    for u in plan.units for m in u.members for p in m.parts}
        member_of = {p.pid: str(getattr(m, "id", id(m)))
                     for u in plan.units for m in u.members for p in m.parts}
    members: dict[str, set[str]] = {}
    acc: dict[str, list[float]] = {}
    lift: dict[str, float] = {}
    #: #1726: the shares on a terrain-adapted member's zero — it cannot move
    fixed: set[str] = set()
    touch = frozenset(getattr(plan, "adapted_frame_pids", ()) or ())
    size: dict[str, dict[str, int]] = {}
    for pid, seat in plan_wide.items():
        if not seat or seat[1] is None or not seat[0]:
            continue
        fid, lf = frame_of.get(pid, ("", 0.0))
        r = unit_root(seat[0])
        k = group_key(r, fid)
        acc.setdefault(k, []).append(float(seat[1]))
        lift[k] = lf
        members.setdefault(k, set()).add(member_of.get(pid, ""))
        if len(seat) > 3 and seat[3] == ADAPTED_SRC and pid in touch:
            # #1726: only the adapted member's OWN frame is held on its
            # zero; another frame chained into the unit seats as before
            fixed.add(k)
        size.setdefault(r, {})[fid] = size.setdefault(r, {}).get(fid, 0) + 1
    # the unit's DOMINANT frame (most parts): the plan-wide datum is
    # spelled in it; another frame chained in is another authored object
    dominant = {r: max(sorted(n), key=lambda f: n[f]) for r, n in size.items()}
    if solo_out is not None and member_of:
        solo_out.update(k for k, ms in members.items() if len(ms) == 1 and "" not in ms)
    out = {}
    for k, zs in acc.items():
        zs.sort()
        out[k] = (zs[len(zs) // 2], lift[k])
    if plan is not None and surface is not None:
        from .airside_group_seat import airside_zeros
        own: dict[str, float] = {}
        az = airside_zeros(plan, plan_wide, surface,
                           lambda unit, fid: group_key(unit_root(unit), fid), own)
        for k in list(out):
            r, fid = k.rsplit("|", 1)
            if k in fixed:
                continue
            if k in az:
                out[k] = (az[k][0], out[k][1])
            elif fid != dominant.get(r) and k in own:
                # a chained frame touching no airside stands on its own
                # ground (KMCI's tower beside the terminal)
                out[k] = (own[k], out[k][1])
        if counts is not None:
            counts["groups_on_airside"] = len(az)
        if counts is not None:
            counts["groups_on_adapted_frame"] = len(fixed)
        if airside_out is not None:
            # the keys seated on the airside floor with their stand-side
            # feet (owner RULINGS 2026-10-23e: airside wins; the #1949 pit
            # join reads them)
            airside_out.update(az)
    return out


def frame_lifts(plan: _t.Any, plan_wide: _t.Mapping[int, tuple]) -> dict[str, float]:
    """``unit root -> the authored lift of its DOMINANT frame`` (the plan
    unit holding most of its parts; ``root_zeros``' reading) for every
    connected unit whose dominant frame was lifted (``OBJECT_AGL``)."""
    size: dict[str, dict[str, int]] = {}
    lift: dict[str, float] = {}
    frame_of = {p.pid: (str(u.id), float(getattr(u, "agl_m", 0.0) or 0.0))
                for u in getattr(plan, "units", ()) or () for m in u.members for p in m.parts}
    for pid, seat in plan_wide.items():
        if not seat or not seat[0] or pid not in frame_of:
            continue
        fid, lf = frame_of[pid]
        r = unit_root(seat[0])
        size.setdefault(r, {})[fid] = size.setdefault(r, {}).get(fid, 0) + 1
        lift[fid] = lf
    out = {}
    for r, n in size.items():
        lf = lift[max(sorted(n), key=lambda f: n[f])]
        if lf > 0.0:
            out[r] = lf
    return out


def carried_lift(record: _t.Any, m: _t.Any, lifts: _t.Mapping[str, float]) -> _t.Any:
    """THE LIFT OF A CARRIED PIECE IS OVER ITS CARRIER'S FRAME (owner sim
    read KMCI 1.0.480, 2026-11-10T15:47Z, "tiny hanging art floating above
    the terminal").  A footless lifted piece a §16g unit carries
    (``footprint_carry.UNIT_CARRY``) is seated on the unit's zero, and a
    frame with no footed member keeps its row's lift (22b (1)) -- so it
    stood its own lift over that zero.  Both lifts are one author's offsets
    over one ground: the piece stands at the carrier's zero plus its lift
    LESS the carrier frame's (``lifts``, :func:`frame_lifts`), baked, with
    no lift left on its row.  KMCI: ``Fountain-KCI`` (+5.90) and
    ``CEILING-DECO`` (+8.40) in the terminal's +8.50 frame stood 5.9 / 8.4
    m over its 310.70 zero against 308.10 / 310.60."""
    from .footprint_carry import UNIT_CARRY
    from .placement_file import named_body
    out, hit = [], False
    for b in record.bodies:
        a = b.anchor
        lc = lifts.get(unit_root(getattr(b, "merged_into", "") or ""), 0.0)
        if (not getattr(b, "lift_m", 0.0) or lc <= 0.0 or a.surface_z is None
                or not str(a.reason).startswith(UNIT_CARRY)):
            out.append(b)
            continue
        zero = float(a.surface_z) - float(a.y_zero) + float(b.lift_m) - lc
        y0 = float(a.surface_z) - zero
        off = tuple(a.offset)
        a2 = _dc.replace(a, y_zero=y0, offset=(off[0], y0, off[2]),
                         reason=f"{a.reason}; its lift {float(b.lift_m):+.2f} over the "
                                f"carrier frame's {lc:+.2f} (zero {zero:.2f})")
        out.append(named_body(m, _dc.replace(b, lift_m=0.0), anchor=a2))
        hit = True
    return _dc.replace(record, bodies=tuple(out)) if hit else record


#: 22o: "bridges, road decks, etc. that touch or even come within a meter of
#: a building must always move together with that building"
TOUCH_M = 1.0


def body_root(b: _t.Any, seats: _t.Mapping[int, tuple],
              file_root: "_t.Mapping[str, str] | None" = None) -> "str | None":
    """The GROUP a body belongs to (owner RULINGS 2026-12-02a, stage 2):
    the one most of its parts are in (``seats``,
    ``footprint_view.group_seats``: part id -> (group root, ...)), else --
    a body with no part in a group, a carried file of orphan geometry --
    its CARRIER's (``merged_into``, through ``file_root``: the written
    file -> its group, filled as the carriers are written); else none.
    No plan-box proximity: the view is the one relation."""
    n: dict[str, int] = {}
    for pid in getattr(b, "pids", ()) or ():
        seat = seats.get(pid)
        if seat and seat[0]:
            r = unit_root(seat[0])
            n[r] = n.get(r, 0) + 1
    if n:
        return max(sorted(n), key=lambda r: n[r])
    carrier = getattr(b, "merged_into", "") or ""
    if carrier and file_root and carrier in file_root:
        return file_root[carrier]
    return None


def group_zero(record: _t.Any, m: _t.Any, plan_wide: _t.Mapping[int, tuple],
               zeros: _t.Mapping[str, tuple[float, float]], counts: dict,
               frame: str = "", tol_m: float = 0.05,
               file_root: "_t.Mapping[str, str] | None" = None,
               adapted_zero: "float | None" = None,
               surface: _t.Any = None, gap_m: float = 0.0,
               afloat: "set[str] | None" = None,
               solo: _t.AbstractSet[str] = frozenset(),
               led: "set[str] | None" = None,
               float_bar: "tuple[float, float] | None" = None,
               held: "set[str] | None" = None) -> _t.Any:
    """R5 / 22o: every body of ``record`` (a placement of frame ``frame``,
    the plan unit id) whose parts belong to a GROUP takes the ONE zero of
    that frame's share of it (:func:`root_zeros`), whatever pass seated it.
    The group is the footprint view's (owner RULINGS 2026-12-02a, stage 2:
    ``plan_wide`` is ``footprint_view.group_seats``); a body carried by one
    of the group's files takes it too (:func:`body_root`).  A body already
    within ``tol_m`` of its target is left as it is.

    THE Q5 GUARD (RULINGS 2026-12-02a Q5, until stage 4): a body the zero
    would RAISE so that one of its lowest contact feet stands more than the
    bar over the ground under it keeps today's seat (``float_bar``: ``(bar,
    band)``, ``[placement] split_bar_m`` and ``split_tol_m``; the feet read
    on ``surface``), counted ``group_zero_kept_afloat``; under the ground is
    accepted (22o).  ``None`` disarms it.  Its file joins ``held`` (the
    plan's, filled across placements), and a body it carries
    (``merged_into``) keeps its seat with it.

    THE Q5 FLOOR: after the pass, a grouped body standing over its
    :func:`_floor` -- on its group's zero or on the seat the guard kept --
    goes down to it with the bodies it carries (:func:`_to_floor`, counted
    ``group_zero_floored``): no object floats more than the bar because of
    its group (owner bar RULINGS 2026-12-01e).

    #1896: A BODY THE ZERO WOULD HANG OVER WATER KEEPS ITS SEAT
    (``anchor_rule.hangs_over_water`` at the target, read on ``surface``
    with ``gap_m`` = ``[cockpit] visual_m``), and so does a body carried by
    one: its file joins ``afloat`` (the plan's, filled across placements),
    which its riders' ``merged_into`` names.  Only a body not yet at its
    unit's zero reaches this — a member the unit pass bound is already
    there — and the unit pass applies the same reading with its rest test
    (``footprint_unit._bind_plan_wide``).

    #1726: ``adapted_zero`` (``adapted_riders.member_zeros``) is the zero of
    the terrain-adapted member this placement's file touches; its
    footless OWN-GROUND pieces, in no unit, hang in that frame and take
    it (KBWI's skylight panes stood 1.1 m under and 2.4 m over it).

    #2060: a body carrying an APPLIED seat tilt that is the ONLY body of
    its share — the share's parts are one member's (``solo``,
    :func:`root_zeros`' ``solo_out``) and no other body of the record
    names its unit — keeps its own zero: the group zero is a LEVEL body's
    datum, and moving the tilt's pinned origin lifts the whole fitted plane
    off its feet (CYLW Hangar_9 +0.78 m).  A tilted body sharing its group
    with any other object still takes the group's zero (22o).

    #2060 round 2: the zero follows the CARRIER.  A body carried on such a
    tilted body is its frame, not another object: the carrier keeps its
    zero when every other body of the record in its share rides it, and
    those riders keep it too.  ``led`` (the plan's, filled here) holds the
    :func:`group_key` of every share whose tilted frame kept its zero; a
    carried body (``merged_into``) of such a share in a LATER record —
    ``cut_order`` writes carriers first — is not moved either."""
    if adapted_zero is not None:
        record = _loose_to(record, m, adapted_zero, tol_m, counts)
    lead = walled_lead(record, m, surface)
    if lead is not None:
        # #1201 (owner sim read 2026-10-28, KSEA 16L): A WALLED PLATE'S DATUM
        # LEADS ITS GROUP — every body of its origin set rides the plate,
        # flush with the safety area (RULINGS 2026-10-27u); the group's median
        # had sunk 16L's plate 2.7 m under the safety area
        if any(b.anchor.surface_z is not None and abs(
                float(b.anchor.surface_z) - float(b.anchor.y_zero) - lead) > tol_m
               for b in record.bodies):
            counts["walled_plate_led_groups"] = counts.get("walled_plate_led_groups", 0) + 1
            return frame_zero(record, m, lead,
                              f"{GROUP_REASON} led by its {m.plate_kind} plate's datum at "
                              f"{lead:.2f} (RULINGS "
                              + ("2026-10-27u, #1201)" if m.plate_kind == "walled"
                                 else "2026-11-20m, #1934)"))
        return record
    if not plan_wide or not zeros:
        return record
    roots = {id(b): body_root(b, plan_wide, file_root) for b in record.bodies}

    def target(r: str) -> "float | None":
        z = zeros.get(group_key(r, frame))
        return None if z is None else z[0]

    def apart(b: _t.Any) -> bool:
        r = roots.get(id(b))
        if r is None or b.anchor.surface_z is None:
            return False
        t = target(r)
        if t is None:
            return False
        z = float(b.anchor.surface_z) - float(b.anchor.y_zero)
        return abs(z - t) > tol_m and id(b) not in kept

    kept: set[int] = set()
    if float_bar is not None and surface is not None:
        # Q5: kept off the group's zero, and so are its riders (``held``)
        held = set() if held is None else held
        for b in record.bodies:
            r = roots.get(id(b))
            t = None if r is None or b.anchor.surface_z is None else target(r)
            if t is not None and apart(b) and (
                    (getattr(b, "merged_into", "") or "") in held
                    or _floats(b, m, t, surface, *float_bar)):
                kept.add(id(b))
                held.add(str(b.new_resource))
        _count(counts, "group_zero_kept_afloat", len(kept))
    if afloat is not None:
        n0 = len(kept)
        for b in record.bodies:
            r = roots.get(id(b))
            t = None if r is None or b.anchor.surface_z is None else target(r)
            if t is not None and apart(b) and _hangs(b, t, surface, gap_m, afloat):
                kept.add(id(b))
                afloat.add(str(b.new_resource))
        _count(counts, "group_zero_kept_over_water", len(kept) - n0)

    def alone(b: _t.Any) -> bool:
        r = roots.get(id(b))
        return (_tilted(b) and not getattr(b, "merged_into", "")
                and group_key(str(r), frame) in solo
                and all(getattr(q, "merged_into", "") == b.new_resource
                        for q in record.bodies
                        if q is not b and roots.get(id(q)) == r))

    leaders = [b for b in record.bodies if alone(b)]
    lead_files = {b.new_resource for b in leaders}
    led = set() if led is None else led
    led.update(group_key(str(roots.get(id(b))), frame) for b in leaders)

    def follows(b: _t.Any) -> bool:
        carrier = getattr(b, "merged_into", "") or ""
        return bool(carrier) and (carrier in lead_files or group_key(
            str(roots.get(id(b))), frame) in led)

    def off(b: _t.Any) -> bool:
        return apart(b) and not alone(b) and not follows(b)

    _count(counts, "group_zero_tilted_kept",
           sum(1 for b in leaders if apart(b)))
    _count(counts, "group_zero_rider_kept", sum(
        1 for b in record.bodies if apart(b) and not alone(b) and follows(b)))
    moved = [b for b in record.bodies if off(b)]
    out = record
    if moved:
        counts["group_zero_bodies"] = counts.get("group_zero_bodies", 0) + len(moved)
        # residual (not decided): a tilted frame in a multi-member share
        # takes the group's LEVEL zero (22o)
        _count(counts, "group_zero_tilted_moved", sum(1 for b in moved if _tilted(b)))
        for r in sorted({roots[id(b)] for b in moved}):
            t = target(r)
            out = _at_zero(out, m, t,
                           lambda b, _r=r: roots.get(id(b)) == _r and off(b),
                           f"{GROUP_REASON} {r} at {t:.2f} (RULINGS 2026-10-22o/q)")
    if float_bar is not None and surface is not None:
        out = _to_floor(out, m, surface, float_bar, roots, counts)
    return out


def _to_floor(record: _t.Any, m: _t.Any, surface: _t.Any,
              float_bar: tuple[float, float], roots: _t.Mapping[int, "str | None"],
              counts: dict) -> _t.Any:
    """Q5 (RULINGS 2026-12-02a, :func:`group_zero`): a body of a group that
    stands, after the group's pass, over its :func:`_floor` -- a standing
    part afloat over the bar, on its group's zero or on the seat the guard
    kept -- goes DOWN to that floor (under the ground is accepted, 22o),
    and the bodies it carries in this record go with it."""
    drop: dict[int, float] = {}
    files: dict[str, tuple[float, float]] = {}
    for b in record.bodies:
        if roots.get(id(b)) is None or b.anchor.surface_z is None or _tilted(b):
            continue
        f = _floor(b, m, surface, *float_bar)
        z = float(b.anchor.surface_z) - float(b.anchor.y_zero)
        if f is not None and z > f + 1e-6:
            drop[id(b)] = f
            files[str(b.new_resource)] = (z, f)
    for b in record.bodies:
        c = files.get(str(getattr(b, "merged_into", "") or ""))
        if c is not None and id(b) not in drop and b.anchor.surface_z is not None \
                and abs(float(b.anchor.surface_z) - float(b.anchor.y_zero) - c[0]) <= 1e-6:
            drop[id(b)] = c[1]
    if not drop:
        return record
    _count(counts, "group_zero_floored", len(drop))
    out = record
    for f in sorted(set(drop.values())):
        out = _at_zero(out, m, f, lambda b, _f=f: drop.get(id(b)) == _f,
                       f"Q5 floor at {f:.2f}: no standing part over the bar "
                       f"(RULINGS 2026-12-02a)")
    return out


def _hangs(b: _t.Any, zero: float, surface: _t.Any, gap_m: float,
           afloat: _t.AbstractSet[str]) -> bool:
    """#1896 (:func:`group_zero`): does body ``b`` stay off its group's
    ``zero`` over water?  Its carrier was kept off (``afloat``); or the unit
    pass LET IT GO over water (``left_unit``, read there with the #1140 rest
    test) and ``zero`` would hang it over water
    (``anchor_rule.hangs_over_water``).  Any other body of the group (a
    bridge's deck piece, a pier's building) is the view's and never asked
    (stage 2: no plan-box joins are left to second-guess)."""
    if (getattr(b, "merged_into", "") or "") in afloat:
        return True
    if surface is None or not str(getattr(b.anchor, "left_unit", "") or ""):
        return False
    from . import anchor_rule as _ar
    pts = tuple(getattr(b, "geom_pts", ()) or ()) or _ar.box_points(
        tuple(getattr(b, "foot_boxes", ()) or ()) or tuple(
            q for q in (getattr(b, "plan_box", None),) if q))
    return _ar.hangs_over_water(
        tuple(getattr(b, "feet", ()) or ()), surface, zero, gap_m, pts)


def _floor(b: _t.Any, m: _t.Any, surface: _t.Any, bar_m: float,
           band_m: float) -> "float | None":
    """THE Q5 FLOOR of body ``b`` (of member ``m``): the highest zero at
    which no STANDING part of it (its authored base within ``bar_m`` of its
    frame's ground) has one of its lowest contact feet (within ``band_m`` of
    the part's lowest) more than ``bar_m`` over the ground under it, read on
    ``surface``.  The body's parts are its components' (the census's
    reading); its lift rides on the zero.  A foot reading no ground is no
    witness; ``None`` when none is."""
    lift = float(getattr(b, "lift_m", 0.0) or 0.0)
    comps = set(getattr(b, "components", ()) or ())
    pids = set(getattr(b, "pids", ()) or ())
    best = None
    for p in getattr(m, "parts", ()) or ():
        feet = tuple(getattr(p, "feet", ()) or ())
        mine = getattr(p, "comp", None) in comps if comps else p.pid in pids
        if not mine or not feet or abs(float(p.base_y)) > bar_m:
            continue
        low = min(float(f[2]) for f in feet) + band_m
        for la, lo, y in feet:
            if float(y) > low:
                continue
            g = surface(float(la), float(lo))
            if g is not None:
                z = float(g) - float(y) - lift + bar_m
                best = z if best is None else min(best, z)
    return best


def _floats(b: _t.Any, m: _t.Any, zero: float, surface: _t.Any, bar_m: float,
            band_m: float) -> bool:
    """The Q5 guard (:func:`group_zero`, :func:`rigid_open`): would ``zero``
    RAISE body ``b`` over its :func:`_floor`?"""
    now = float(b.anchor.surface_z) - float(b.anchor.y_zero)
    if zero <= now:
        return False
    f = _floor(b, m, surface, bar_m, band_m)
    return f is not None and zero > f


def _count(counts: dict, key: str, n: int) -> None:
    if n:
        counts[key] = counts.get(key, 0) + n


def _tilted(b: _t.Any) -> bool:
    """#2060: the body carries an APPLIED seat tilt (10-01k Q1,
    ``placement_seat_tilt``): its plane is fitted to its own feet and
    pinned at its origin, so a group zero moving that origin lifts or sinks
    the whole tilted plane off the ground it was fitted to (CYLW Hangar_9:
    +0.78 m, every wall afloat)."""
    s = getattr(b, "seat", None)
    return bool(s is not None and getattr(s, "applied", False))


def _loose_to(record: _t.Any, m: _t.Any, zero: float, tol_m: float,
              counts: dict) -> _t.Any:
    """``record`` with its footless own-ground bodies more than ``tol_m``
    off ``zero`` moved onto it (:func:`group_zero`'s #1726 clause)."""
    from .placement_file import OWN_GROUND

    def take(b: _t.Any) -> bool:
        a = b.anchor
        return (a.surface_z is not None and str(a.reason).startswith(OWN_GROUND)
                and abs(float(a.surface_z) - float(a.y_zero) - zero) > tol_m)
    n = sum(1 for b in record.bodies if take(b))
    if not n:
        return record
    counts["adapted_frame_loose_bodies"] = counts.get("adapted_frame_loose_bodies", 0) + n
    return _at_zero(record, m, zero, take,
                    f"{ADAPTED_ZERO_REASON} at "
                    f"{zero:.2f} (#1726, RULINGS 2026-10-22o)")


#: the plate kinds whose datum LEADS its §16g unit and its connected group:
#: a runway-end walled plate (#1201, RULINGS 2026-10-27u) and a retaining
#: wall's footing on its low side (#1934 R3, RULINGS 2026-11-20m; ``airport/retaining_seat``)
#: and a bridge over a portal's cut's deck end (#2120 S; ``airport/cut_bridge``)
LEAD_PLATES = frozenset({"walled", "retaining", CUT_BRIDGE_PLATE})

#: the leading plates that stay OUT of every §16g unit (#2120 R2 W5; 16k,
#: 14a (2)): a retaining wall's -- a wall never chains a building and its
#: plate is never another frame's zero; only a runway-end WALLED plate
#: leads a unit (#1977, :func:`walled_unit_zero`)
UNIT_FREE_PLATES = LEAD_PLATES - {"walled"}


def walled_lead(record: _t.Any, m: _t.Any, surface: _t.Any = None) -> "float | None":
    """The zero of a LEADING PLATE's datum (:data:`LEAD_PLATES`; #1201,
    RULINGS 2026-10-27u: the plate sits flush with the safety area and every
    body of its origin set rides it): the first body seated on its datum,
    else -- a body the §16g unit pass re-anchored -- the plate's own datum on
    ``surface`` (:func:`walled_unit_zero`); ``None`` for any other member.
    #1934 R3: KLAX ``Fence_Terminal_1.obj``'s unit pass and group stood its
    footing on the ground under its plan, 3.2 m over the apron it retains."""
    if getattr(m, "plate_kind", "") not in LEAD_PLATES:
        return None
    for b in record.bodies:
        a = b.anchor
        if a.surface_z is not None and getattr(a, "datum", False):
            return float(a.surface_z) - float(a.y_zero)
    return None if surface is None else walled_unit_zero((m,), surface)


#: the §16g unit datum source of a unit holding a walled plate
WALLED_SRC = "walled_plate"


def plate_led(m: _t.Any) -> bool:
    """Whether member ``m`` carries a LEADING plate (:data:`LEAD_PLATES`):
    its record rides the plate's datum (:func:`walled_lead`) whatever else
    seats it -- an airside or open-frame record too (#2120: KATL's
    ``katl127_wall``, chained to the control tower beside the apron, stood
    on the tower's pad 10 m over its datum)."""
    return getattr(m, "plate_kind", "") in LEAD_PLATES


def walled_unit_zero(members: _t.Iterable[_t.Any], surface: _t.Any) -> "float | None":
    """The zero of a §16g unit that holds a RUNWAY-END WALLED PLATE (#1201,
    #1977): the plate's datum — the median of the surface at its seat
    stations less its ``plate_y`` (the §16e datum ``anchor_rule.datum_of``
    states for ``plate_kind == "walled"``) — so the unit's other bodies ride
    the plate instead of their walls' feet (KCRW 05's overrun deck stood
    38.6 m over the runway end on its 46 m wall's foot); ``None`` when no
    member is one or no station reads a surface."""
    for m in members:
        if getattr(m, "plate_kind", "") not in LEAD_PLATES or getattr(m, "plate_y", None) is None:
            continue
        zs = [surface(float(q[0]), float(q[1])) for q in (getattr(m, "plate_stations", ()) or ())]
        zs = [float(z) for z in zs if z is not None]
        if zs:
            # the station ``anchor_rule._datum_anchor`` anchors the plate's
            # own body at (the upper median of an even count): one plate,
            # one reading (#2120 S: a mean of the middle two split KATL's
            # cut bridge 0.17 m from its own plate body)
            return sorted(zs)[len(zs) // 2] - float(m.plate_y)
    return None
