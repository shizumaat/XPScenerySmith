"""ONE ZERO PER CONNECTED GROUP (owner RULINGS 2026-10-22c/f, 2026-10-22o;
#1214 round 3, R5).

Owner, 2026-10-23T01:10:51Z (22o): "connected objects stay as one group,
even if parts end up under ground ... we only split and seat separately,
objects that are clearly at least a couple meters apart with no above
ground connecting shape, so bridges, road decks, etc. that touch or even
come within a meter of a building must always move together with that
building."

Two passes, both applied to one placement's record after its bodies are
formed and before the lift and the cut:

* :func:`rigid_open` — an OPEN frame (every member a deck or a deck
  candidate: a bridge, a canopy) takes ONE zero per placement: the deck
  datum where a body carries it, else the lowest (10-22c: no support
  floats).  Moved out of ``placement_plan``.
* :func:`group_zero` — every body whose parts belong to one CONNECTED SET
  (a §16g footprint unit's ROOT: the pad-level and block passes cut one
  connected unit into pieces, ``fu:16:6938/p2/b1``, and 22o puts the
  pieces back together) takes that set's one zero — basin rims, line
  segments, viaduct spans, decks, garage connectors alike; no per-pass
  datum for a group member.  The set's zero is the median of its pieces'
  zeros over its parts (:func:`root_zeros`).  The §16g chain is the
  "touch or within a metre" relation (``[placement] touch_m``); a body
  none of whose parts is chained keeps its own seat.

Each re-anchored body's file is renamed for what it now bakes (R1,
``placement_file.named_body``).
"""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

from .adapted_riders import ADAPTED_SRC, ADAPTED_ZERO_REASON
from .cut_portal_seat import CUT_BRIDGE_PLATE

__all__ = ["OPEN_KINDS", "rigid_open", "open_sets", "open_zero", "frame_zero", "unit_root",
           "frame_lifts", "carried_lift",
           "group_key", "root_zeros", "body_root",
           "frame_root_boxes", "RootIndex", "merge_frame_roots", "unchained_links",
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


def rigid_open(record: _t.Any, m: _t.Any, open_frame: bool) -> _t.Any:
    """Owner RULINGS 2026-10-22c (#1214): "prioritize the canopy or bridge
    deck, and that the pillars or supports stay attached, then seating the
    whole unit so no pillars are floating" — and 10-22f: "they should
    always move as a group".  Every body of a placement in an OPEN frame
    takes ONE zero: the deck's datum where a body carries it, else the
    LOWEST of the bodies' own zeros, so no support floats.  A body whose
    seat tilt is baked into its vertices leaves the placement as it was.

    ONE STRUCTURE IS ONE CONNECTED SET (#1599, 22o: "we only split and
    seat separately, objects that are clearly at least a couple meters
    apart with no above ground connecting shape"): one placement may hold
    many structures — KATL's ``techo1.obj`` is 51 roofs over 600 m, each
    on its own hall — so the one zero is taken per set of bodies whose
    geometry boxes touch or come within :data:`TOUCH_M`
    (:func:`open_sets`); a body alone in its set keeps its own seat, and a
    set holding a body its building carries rests on that building."""
    bodies = record.bodies
    if not open_frame or len(bodies) < 2:
        return record
    if any(getattr(b.seat, "applied", False) for b in bodies if b.seat is not None):
        return record
    out = record
    for group in open_sets(bodies):
        zs = [float(b.anchor.surface_z) - float(b.anchor.y_zero) for b in group
              if b.anchor.surface_z is not None]
        if len(zs) < 2 or max(zs) - min(zs) <= 0.05:
            continue
        target = _set_zero(group)
        ids = {id(b) for b in group}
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


def open_sets(bodies: _t.Sequence[_t.Any]) -> list[list[_t.Any]]:
    """The bodies of one placement in CONNECTED SETS: two bodies are one
    set where their geometry boxes (``geom_box``, else ``plan_box``) touch
    or come within :data:`TOUCH_M`.  A body with no box joins every set
    (the reading before #1599), so a record with no boxes is one set."""
    boxes = [getattr(b, "geom_box", None) or getattr(b, "plan_box", None)
             for b in bodies]
    if any(q is None for q in boxes):
        return [list(bodies)]
    up = list(range(len(bodies)))

    def find(i: int) -> int:
        while up[i] != i:
            up[i] = up[up[i]]
            i = up[i]
        return i
    for i in range(len(bodies)):
        for j in range(i + 1, len(bodies)):
            if find(i) != find(j) and _gap_m(tuple(boxes[i]), [boxes[j]]) <= TOUCH_M:
                up[find(i)] = find(j)
    sets: dict[int, list[_t.Any]] = {}
    for i, b in enumerate(bodies):
        sets.setdefault(find(i), []).append(b)
    return list(sets.values())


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
            # feet (``unchained_links``' precedence, owner RULINGS
            # 2026-10-23e: airside wins)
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


def frame_root_boxes(u: _t.Any, plan_wide: _t.Mapping[int, tuple]
                     ) -> "RootIndex":
    """``root -> the plan boxes of its parts`` in ONE frame (plan unit
    ``u``) — what an unchained body of the frame is measured against.  A
    LINE part's box is no root's (RULINGS 2026-11-14a (2)): a fence never
    merges two roots nor takes a body into its unit."""
    out: dict[str, list[tuple]] = {}
    for m in getattr(u, "members", ()) or ():
        for p in getattr(m, "parts", ()) or ():
            seat = plan_wide.get(p.pid)
            if (seat and seat[0] and getattr(p, "box", None)
                    and not getattr(p, "line", False)):
                out.setdefault(unit_root(seat[0]), []).append(tuple(p.box))
    return RootIndex(out)


def merge_frame_roots(root_boxes: _t.Mapping[str, _t.Sequence[tuple]],
                      parts: "_t.Mapping[str, int] | None" = None
                      ) -> dict[str, str]:
    """``root -> the root it moves with`` inside ONE frame: connected units
    whose parts touch or come within :data:`TOUCH_M` of each other are one
    group (22o: a thin deck or a viaduct links two halls even where the
    §16g chain, which never links through a thin body, keeps them apart);
    each group moves with its largest unit (``parts``: parts per root, else
    the box count)."""
    roots = sorted(root_boxes)
    size = {r: (parts or {}).get(r, len(root_boxes[r])) for r in roots}
    up = {r: r for r in roots}

    def find(r: str) -> str:
        while up[r] != r:
            up[r] = up[up[r]]
            r = up[r]
        return r
    hull = {r: _hull(root_boxes[r]) for r in roots}
    for i, a in enumerate(roots):
        for b in roots[i + 1:]:
            if find(a) == find(b) or _gap_m(hull[a], [hull[b]]) > TOUCH_M:
                continue
            small, big = sorted((a, b), key=lambda r: len(root_boxes[r]))
            if any(_gap_m(q, root_boxes[big]) <= TOUCH_M for q in root_boxes[small]):
                ra, rb = find(a), find(b)
                keep, drop = sorted((ra, rb), key=lambda r: (-size[r], r))
                up[drop] = keep
    return {r: find(r) for r in roots}


def unchained_links(u: _t.Any, plan_wide: _t.Mapping[int, tuple],
                    merged: "_t.Mapping[str, str] | None" = None,
                    airside: "_t.Mapping[str, tuple] | _t.AbstractSet[str]" = frozenset(),
                    counts: "dict | None" = None) -> dict[str, str]:
    """``root -> the root it moves with`` inside ONE frame (plan unit
    ``u``), read THROUGH ITS UNCHAINED PARTS (#1214 round 6; 22o: pieces
    that "touch or even come within a meter of a building must always move
    together with that building"): the frame's parts are a graph, two parts
    joined where their footprint RINGS come within :data:`TOUCH_M` and one
    of them is UNCHAINED (a thin deck, a railing, a road surface: no §16g
    unit holds it); the units a component holds are one group.  Rings,
    never plan boxes: the boxes of an unlifted shared-datum frame overlap
    neighbours 20 m away.

    AIRSIDE WINS (owner RULINGS 2026-10-23e): the group moves with its
    AIRSIDE-SEATED unit (``airside``: the :func:`group_key` s
    ``airside_group_seat.airside_zeros`` seated, with their ``(zero, feet
    read)``) and the groundside units take its zero; with none, with its
    largest unit.  A component holding SEVERAL airside-seated units moves
    with the one whose floor the MOST stand-side feet read, and every other
    share, airside and groundside alike, takes its zero (counted,
    ``unchained_airside_joined``): LFPG T2 (1.0.424) kept its halls and its
    trench block apart as six roots, the group floating where the trench
    block's floor won.  ``merged`` (``merge_frame_roots``' answer) is
    composed in.

    A LINE part (a fence, wall or barrier: ``Part.line``) is no node of the
    graph: it forms no body with what it touches and never joins two units
    into one group (owner RULINGS 2026-11-14a (2), restating 23e for lines;
    LOWS: the perimeter fence touching Terminal_42 and Terminal_35 glued a
    1.1 km group into one height).  Such a line can also be a part of a
    MIXED file, which ``Part.line`` (a whole file's verdict) does not see;
    a component is therefore read again without its line-shaped parts where
    it would put several airside units on one floor
    (:func:`_parted_at_lines`, #2266)."""
    import math

    from shapely.geometry import Polygon
    from shapely.strtree import STRtree

    from ..law import Law
    from .line_object import is_line_outline, line_law
    law = line_law(Law.load())
    la0, lo0 = (float(q) for q in u.anchor)
    ml, mo = 111132.0, 111320.0 * math.cos(math.radians(la0))
    fid = str(getattr(u, "id", ""))
    base = dict(merged or {})
    geoms, owner = [], []
    loose_line: list[bool] = []   # an unchained, ground-standing, line-shaped part
    size: dict[str, int] = {}
    for m in getattr(u, "members", ()) or ():
        for p in getattr(m, "parts", ()) or ():
            seat = plan_wide.get(p.pid)
            r = unit_root(seat[0]) if seat and seat[0] else None
            if r is not None:
                r = base.get(r, r)
                size[r] = size.get(r, 0) + 1
            if getattr(p, "line", False):
                continue           # 14a (2): a line joins nothing
            for rg in getattr(p, "rings", ()) or ():
                if len(rg) < 3:
                    continue
                g = Polygon([((lo - lo0) * mo, (la - la0) * ml) for la, lo in rg])
                if not g.is_valid:
                    g = g.buffer(0.0)
                if not g.is_empty:
                    geoms.append(g)
                    owner.append(r)
                    loose_line.append(r is None and bool(getattr(p, "feet", ()))
                                      and is_line_outline(g, float(getattr(
                                          p, "height_m", 0.0) or 0.0), law))
    if len(size) < 2 or not geoms:
        return base
    a, b = STRtree(geoms).query(geoms, predicate="dwithin", distance=TOUCH_M)
    edges = [(i, j) for i, j in zip(a.tolist(), b.tolist(), strict=True)
             if i < j and (owner[i] is None or owner[j] is None)]
    comp = _units_joined(owner, edges)
    if any(_airside_of(rs, fid, airside) > 1 for rs in comp):
        free = [(i, j) for i, j in edges if not (loose_line[i] or loose_line[j])]
        comp = _parted_at_lines(comp, _units_joined(owner, free), fid, airside, counts)
    out = dict(base)
    n_joined = 0
    for rs in comp:
        if len(rs) < 2:
            continue
        n_joined += sum(1 for r in rs if group_key(r, fid) in airside) > 1
        keep = _group_keep(rs, fid, airside, size)
        for r in rs:
            if r != keep:
                out[r] = keep
    out = _resolved(out)
    if counts is not None and n_joined:
        k = "unchained_airside_joined"
        counts[k] = counts.get(k, 0) + n_joined
    return out


def _units_joined(owner: _t.Sequence["str | None"],
                  edges: _t.Iterable[tuple[int, int]]) -> list[set[str]]:
    """The units (``owner`` of each graph node; ``None``: an unchained
    part) each component of ``edges`` holds."""
    up = list(range(len(owner)))

    def find(i: int) -> int:
        while up[i] != i:
            up[i] = up[up[i]]
            i = up[i]
        return i
    for i, j in edges:
        ri, rj = find(i), find(j)
        if ri != rj:
            up[ri] = rj
    comp: dict[int, set[str]] = {}
    for i, r in enumerate(owner):
        if r is not None:
            comp.setdefault(find(i), set()).add(r)
    return list(comp.values())


def _airside_of(rs: _t.Iterable[str], fid: str, airside: _t.Any) -> int:
    """How many of the units ``rs`` (frame ``fid``) are airside-seated."""
    return sum(1 for r in rs if group_key(r, fid) in airside)


def _parted_at_lines(comp: list[set[str]], free: list[set[str]], fid: str,
                     airside: _t.Any, counts: "dict | None") -> list[set[str]]:
    """``comp`` with each group of SEVERAL airside-seated units replaced by
    its groups in ``free`` (the same graph without the unchained, ground-
    standing, line-shaped parts) WHERE those part its airside units: a fence
    joins nothing (owner RULINGS 2026-11-14a (2)), so it never takes one
    terminal off its own airside floor to another's (#2266: MMUN, a gate of
    two 4 m fence panels put a terminal at 4.30 on the 5.52 floor of one
    390 m away).  Airside units any other part joins stay one group (23e,
    LFPG T2), and a group with one airside unit is not read again."""
    out = []
    for rs in comp:
        if _airside_of(rs, fid, airside) > 1:
            parts: list[set[str]] = []
            for q in (f & rs for f in free):
                # one unit's parts lie in several pieces of the graph
                met = [o for o in parts if o & q]
                parts = [o for o in parts if not o & q] + ([q.union(*met)] if q else [])
            apart = sum(1 for q in parts if _airside_of(q, fid, airside))
            if apart > 1:
                out.extend(parts)
                if counts is not None:
                    k = "unchained_parted_at_lines"
                    counts[k] = counts.get(k, 0) + apart
                continue
        out.append(rs)
    return out


def _group_keep(rs: _t.Iterable[str], fid: str, airside: _t.Any,
               size: _t.Mapping[str, int]) -> str:
    """The root a group of connected units ``rs`` (one frame ``fid``)
    moves with — the ONE rule every within-frame join reads (23e): its
    AIRSIDE-SEATED unit (``airside``: ``group_key`` -> ``(zero, feet
    read)``) whose floor the most stand-side feet read; with none, its
    largest unit (``size``: parts per root), ties by name."""
    rs = sorted(rs)
    air = [r for r in rs if group_key(r, fid) in airside]
    if air:
        return max(air, key=lambda r: _feet_read(airside, group_key(r, fid)))
    return max(rs, key=lambda r: size.get(r, 0))


def _resolved(links: _t.Mapping[str, str]) -> dict[str, str]:
    """``links`` (root -> the root it moves with) followed to the end of
    each chain, so every root names its group's final root."""
    out = dict(links)
    for r in list(out):
        t, seen = out[r], {r}
        while t in out and t not in seen:
            seen.add(t)
            t = out[t]
        out[r] = t
    return out


def _feet_read(airside: _t.Any, key: str) -> int:
    """The stand-side feet ``airside_zeros`` read for ``key`` (0 for a
    bare key set): the witness that picks a group's one airside zero."""
    v = airside.get(key) if hasattr(airside, "get") else None
    return int(v[1]) if isinstance(v, tuple) and len(v) > 1 else 0


def _hull(boxes: _t.Sequence[tuple]) -> tuple:
    return (min(q[0] for q in boxes), min(q[1] for q in boxes),
            max(q[2] for q in boxes), max(q[3] for q in boxes))


def body_root(b: _t.Any, plan_wide: _t.Mapping[int, tuple],
              file_root: "_t.Mapping[str, str] | None" = None,
              root_boxes: "_t.Mapping[str, _t.Sequence[tuple]] | None" = None
              ) -> "str | None":
    """The connected unit the body's seat already names (its anchor's
    ``family``, a §16g unit — its own, or its carrier's), else the one most
    of its parts belong to; for a body none of whose parts is chained,
    its CARRIER's (``merged_into``, through
    ``file_root``: the written file -> its unit, filled as the carriers are
    written), else the unit of its own frame whose parts its plan box
    touches or comes within :data:`TOUCH_M` of (``root_boxes``,
    :func:`frame_root_boxes`; the nearest)."""
    fam = str(getattr(getattr(b, "anchor", None), "family", "") or "")
    if fam.startswith("fu:"):
        # seated by a unit already (its own, or its carrier's): that unit
        return unit_root(fam)
    n: dict[str, int] = {}
    for pid in getattr(b, "pids", ()) or ():
        seat = plan_wide.get(pid)
        if seat and seat[0]:
            r = unit_root(seat[0])
            n[r] = n.get(r, 0) + 1
    if n:
        return max(sorted(n), key=lambda r: n[r])
    carrier = getattr(b, "merged_into", "") or ""
    if carrier and file_root and carrier in file_root:
        return file_root[carrier]
    box = getattr(b, "plan_box", None) or getattr(b, "geom_box", None)
    if box and root_boxes:
        index = root_boxes if isinstance(root_boxes, RootIndex) else RootIndex(root_boxes)
        best = None
        for r in index.near(tuple(box), TOUCH_M):
            g = _gap_m(tuple(box), index.boxes(r))
            if g is not None and g <= TOUCH_M and (best is None or g < best[0]):
                best = (g, r)
        if best is not None:
            return best[1]
    return None


class RootIndex(dict):
    """:func:`frame_root_boxes`' ``root -> boxes``, read by :func:`body_root`
    once per frame rather than once per body (MMUN: 43,412 bodies x 77
    roots re-read every root's boxes): each root's boxes as one array, and
    the roots whose HULL comes within reach of a box — the gap to a hull
    bounds the gap to every box in it, so no other root can be within
    reach.  The mapping it was built from is never changed after."""

    def __init__(self, root_boxes: _t.Mapping[str, _t.Sequence[tuple]]) -> None:
        import numpy as np
        super().__init__(root_boxes)
        self._roots = sorted(self)
        self._arr = {r: np.asarray(self[r], dtype=float).reshape(-1, 4) for r in self._roots}
        self._hull = np.array([(a[:, 0].min(), a[:, 1].min(), a[:, 2].max(), a[:, 3].max())
                               if len(a) else (np.inf, np.inf, -np.inf, -np.inf)
                               for a in (self._arr[r] for r in self._roots)]).reshape(-1, 4)

    def boxes(self, r: str) -> _t.Any:
        return self._arr[r]

    def near(self, box: tuple, reach_m: float) -> list[str]:
        """The roots, in sorted order, whose hull is within ``reach_m`` of ``box``."""
        import numpy as np

        from . import anchor_rule as _ar
        if not self._roots:
            return []
        q = self._hull
        ml, mo = _ar._m_per_deg(0.5 * (box[0] + box[2]))
        dla = np.maximum(0.0, np.maximum(box[0] - q[:, 2], q[:, 0] - box[2])) * ml
        dlo = np.maximum(0.0, np.maximum(box[1] - q[:, 3], q[:, 1] - box[3])) * mo
        ok = np.sqrt(dla * dla + dlo * dlo) <= reach_m
        return [r for r, k in zip(self._roots, ok, strict=True) if k]


def _gap_m(box: tuple, boxes: _t.Any) -> "float | None":
    """The least plan gap in metres between ``box`` and any of ``boxes``
    (``placement_boxes.box_gap_m``'s reading, over an array at once)."""
    import numpy as np

    from . import anchor_rule as _ar
    q = np.asarray(boxes, dtype=float).reshape(-1, 4)
    if not len(q):
        return None
    ml, mo = _ar._m_per_deg(0.5 * (box[0] + box[2]))
    dla = np.maximum(0.0, np.maximum(box[0] - q[:, 2], q[:, 0] - box[2])) * ml
    dlo = np.maximum(0.0, np.maximum(box[1] - q[:, 3], q[:, 1] - box[3])) * mo
    return float(np.sqrt(dla * dla + dlo * dlo).min())


def group_zero(record: _t.Any, m: _t.Any, plan_wide: _t.Mapping[int, tuple],
               zeros: _t.Mapping[str, tuple[float, float]], counts: dict,
               frame: str = "", tol_m: float = 0.05,
               file_root: "_t.Mapping[str, str] | None" = None,
               root_boxes: "_t.Mapping[str, _t.Sequence[tuple]] | None" = None,
               merged: "_t.Mapping[str, str] | None" = None,
               adapted_zero: "float | None" = None,
               surface: _t.Any = None, gap_m: float = 0.0,
               afloat: "set[str] | None" = None,
               solo: _t.AbstractSet[str] = frozenset(),
               led: "set[str] | None" = None) -> _t.Any:
    """R5 / 22o: every body of ``record`` (a placement of frame ``frame``,
    the plan unit id) whose parts belong to a connected unit takes the ONE
    zero of that frame's share of it (:func:`root_zeros`), whatever pass
    seated it.  A body carried by one of the unit's files takes it too
    (:func:`body_root`).  A body already within ``tol_m`` of its target is
    left as it is.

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
    if root_boxes and not isinstance(root_boxes, RootIndex):
        root_boxes = RootIndex(root_boxes)
    roots = {id(b): body_root(b, plan_wide, file_root, root_boxes)
             for b in record.bodies}
    if merged:
        roots = {k: (merged.get(r, r) if r else r) for k, r in roots.items()}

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
    if afloat is not None:
        for b in record.bodies:
            r = roots.get(id(b))
            t = None if r is None or b.anchor.surface_z is None else target(r)
            if t is not None and apart(b) and _hangs(b, r, t, surface, gap_m, afloat,
                                                   plan_wide, file_root):
                kept.add(id(b))
                afloat.add(str(b.new_resource))
        if kept:
            counts["group_zero_kept_over_water"] = \
                counts.get("group_zero_kept_over_water", 0) + len(kept)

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
    if not moved:
        return record
    counts["group_zero_bodies"] = counts.get("group_zero_bodies", 0) + len(moved)
    # residual (not decided): a tilted frame in a multi-member share takes
    # the group's LEVEL zero (22o)
    _count(counts, "group_zero_tilted_moved", sum(1 for b in moved if _tilted(b)))
    out = record
    for r in sorted({roots[id(b)] for b in moved}):
        t = target(r)
        out = _at_zero(out, m, t,
                       lambda b, _r=r: roots.get(id(b)) == _r and off(b),
                       f"{GROUP_REASON} {r} at {t:.2f} (RULINGS 2026-10-22o/q)")
    return out


def _hangs(b: _t.Any, root: str, zero: float, surface: _t.Any, gap_m: float,
           afloat: _t.AbstractSet[str], plan_wide: _t.Mapping[int, tuple],
           file_root: "_t.Mapping[str, str] | None") -> bool:
    """#1896 (:func:`group_zero`): does body ``b`` stay off unit ``root``'s
    ``zero`` over water?  Its carrier was kept off (``afloat``); or ``zero``
    would hang it over water (``anchor_rule.hangs_over_water``) and its only
    tie to the unit is one no pass weighed it on — the unit pass LET IT GO
    over water (``left_unit``, read there with the #1140 rest test), or its
    root is :func:`body_root`'s last fallback, plan-box proximity, with no
    part chained, no unit seat and no carrier in the unit.  A body chained
    into the unit (a bridge's deck piece, a pier's building) is never
    asked."""
    if (getattr(b, "merged_into", "") or "") in afloat:
        return True
    if surface is None:
        return False
    a = b.anchor
    left = unit_root(str(getattr(a, "left_unit", "") or "")) == root
    fam = str(getattr(a, "family", "") or "")
    chained = (fam.startswith("fu:")
               or any((plan_wide.get(q) or ("",))[0] for q in getattr(b, "pids", ()) or ())
               or (getattr(b, "merged_into", "") or "") in (file_root or {}))
    if not left and chained:
        return False
    from . import anchor_rule as _ar
    pts = tuple(getattr(b, "geom_pts", ()) or ()) or _ar.box_points(
        tuple(getattr(b, "foot_boxes", ()) or ()) or tuple(
            q for q in (getattr(b, "plan_box", None),) if q))
    return _ar.hangs_over_water(
        tuple(getattr(b, "feet", ()) or ()), surface, zero, gap_m, pts)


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
