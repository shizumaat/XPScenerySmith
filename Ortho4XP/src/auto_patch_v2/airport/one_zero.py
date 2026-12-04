"""ONE ZERO PER GROUP, NOTHING AFTER IT (spec ``one-seat-mechanism-20261204``
§6 A1; owner RULINGS 2026-12-04a (0), 2026-12-04b (1)/(2), 2026-12-04c/d).

A footprint-view group (objects under 0.5 m apart, ``footprint_view``; a
cut long connector parts it, 12-04c) is ONE rigid body with ONE zero:
every member keeps its authored height over that zero, whatever placement,
plan unit (DSF row frame) or pass it came from -- MSL-authored rows
included (12-04b (2)).  The object stage keys the zero PER GROUP
(:func:`seats`), applies it as the LAST seat of a record's chain
(``open_frame_seat.group_zero`` read with :func:`keyed`: every frame of a
group maps to the one key ``root|``), and the passes over the final bodies
leave those bodies alone (``touch_seat.Fixed.rigid``, ``split_bar``'s
held bodies, ``tilt_float``'s ``fixed``).

THE ZERO.  B1 (the patch half, RULINGS 2026-12-04a) seats every group once
at the between-stages hook and publishes it on the rebake plan as
``group_seats``; :func:`published` reads it in any of the shapes
:func:`_rows` lists and tolerates its absence.  Until then, and for a group
it does not name, the zero is today's ``open_frame_seat.root_zeros``
(keyed per ``root|frame``) REDUCED to one value per group
(:func:`reduced`):

1. a share on a terrain-adapted member (#1726; a rock or hill shell the
   terrain grades to, 12-04a (6)) -- it cannot move;
2. else the share touching airside pavement with the most contact feet
   (22q / 23b; 12-04a (4): the largest airside contact seats the group);
3. else the DOMINANT frame's share (most parts) -- ``root_zeros``' own
   reading of which frame spells the group's datum;
4. a group holding an ISOLATED share (``isolated_seat``: a small object
   standing apart, on its lowest contact feet; 12-04b (3) keeps that seat)
   takes the share's zero over rule 3's -- never over 1 or 2 -- and every
   body of it is written there;
5. a group ``root_zeros`` gives no zero (none of its parts has a plan-wide
   seat: a lone building, a group of clutter) stands at the MEDIAN GROUND
   under it (12-04b (2)'s last rule): the median of ``ground - y`` over the
   ground-contact feet of its STANDING solid parts -- an authored base
   within the plan's elevated base of its frame's ground (a deck 5 m up
   does not vote) -- (:func:`median_ground`);
6. a group with none of these (no standing part: a roof or a deck riding
   another group's body) takes the zero of its FIRST body the chain seats
   (``placement_plan``'s ``_seat_chain``, :func:`first_seat`) -- a loose
   piece of a frame touching a terrain-adapted shell read in that shell's
   frame first (#1726, ``open_frame_seat.loose_to``).

ONE FILE, ONE GROUP.  A carried piece of a group that stands on the
ground rides no OTHER group's body (:func:`own_group_carriers`): it is
written at its own group's zero.  A group that only rides (a roof sign,
a gantry light) keeps its carrier and sits at its authored offset from it.

THE EXCEPTED CLASSES (12-04a (5)/(6), 12-04c, 12-04d) keep their own seat
and take no group zero; a grouped body so routed carries :func:`tagged`'s
marker ``[own seat: <class> (<ruling>)]`` in its anchor reason, which the
rigidity census (``tools/seat_feet_census.py --rigidity``) reads as its
declared class.  The classes are :data:`CLASSES`.
"""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

from .open_frame_seat import group_key, unit_root

__all__ = ["ANY_FRAME", "CLASSES", "GroupSeat", "OWN_SEAT", "TOL_M", "first_seat",
           "keyed", "median_ground", "own_group_carriers", "published", "reduced",
           "seats", "solo_keys", "standing_roots", "tag_of", "tagged"]

#: a body within this of its group's zero is at it (the census bar is
#: 0.01 m of spread; ``group_zero``'s own default, 0.05 m, leaves 0.1 m)
TOL_M = 0.001

#: the declared classes a grouped body may keep its own seat by, and the
#: ruling that excepts each
CLASSES: dict[str, str] = {
    "long_connector": "RULINGS 2026-12-04c",   # cut connectors and what rides them
    "bridge": "RULINGS 2026-12-04a (5)",        # airside deck, refused / free bridge
    "pit": "RULINGS 2026-12-04a (6)",           # leading plates, pack cuts, portals
    "soft": "RULINGS 2026-12-04a (6)",          # vegetation / soft groups (12-03d)
    "shell": "RULINGS 2026-12-04a (6)",         # terrain-adapted frames (#1726)
}

#: the marker a routed body's anchor reason carries (:func:`tagged`)
OWN_SEAT = " [own seat: {cls} ({why})]"
_OWN_SEAT_HEAD = " [own seat: "

#: the frame every key of the one-zero map is spelled in (:func:`keyed`)
ANY_FRAME = ""


class GroupSeat(_t.NamedTuple):
    """One group's seat: its zero and where it came from."""

    z0: float
    source: str


def _rows(raw: _t.Any) -> _t.Iterator[tuple[int, float, str]]:
    """``(gid, z0, source)`` of every row of a published ``group_seats``:
    a mapping ``gid -> z0 | {"z0": .., "source": ..} | (z0, source)``, or a
    sequence of ``{"gid", "z0", "source"}`` dicts or ``[gid, z0(, source)]``
    rows (spec §5 step 3: ``GroupSeat {gid, z0, source}``)."""
    if hasattr(raw, "items"):
        items = list(raw.items())
    else:
        items = [(r.get("gid"), r) if hasattr(r, "get") else
                 (getattr(r, "gid", None), r) if hasattr(r, "gid") else (r[0], tuple(r[1:]))
                 for r in raw]
    for gid, v in items:
        if hasattr(v, "get"):
            z, src = v.get("z0"), v.get("source", "")
        elif hasattr(v, "z0"):
            z, src = v.z0, getattr(v, "source", "")
        elif isinstance(v, (tuple, list)):
            z, src = (v[0] if v else None), (v[1] if len(v) > 1 else "")
        else:
            z, src = v, ""
        if gid is None or z is None:
            continue
        yield int(gid), float(z), str(src or "")


def published(plan: _t.Any) -> dict[str, GroupSeat]:
    """``group root -> GroupSeat`` read off the rebake plan's ``group_seats``
    (B1, RULINGS 2026-12-04a; ``footprint_view.group_root`` spells the
    root); empty when the plan carries none or it cannot be read."""
    from .footprint_view import group_root
    raw = getattr(plan, "group_seats", None)
    if not raw:
        return {}
    try:
        return {group_root(g): GroupSeat(z, f"published:{s}" if s else "published")
                for g, z, s in _rows(raw)}
    except (TypeError, ValueError, IndexError, KeyError, AttributeError):
        return {}


def _parts_by_share(plan: _t.Any, gw: _t.Mapping[int, tuple]) -> dict[str, int]:
    """``root|frame -> parts`` over the plan's grouped parts."""
    n: dict[str, int] = {}
    for u in plan.units:
        for m in u.members:
            for p in m.parts:
                seat = gw.get(p.pid)
                if seat and seat[0]:
                    k = group_key(unit_root(seat[0]), str(u.id))
                    n[k] = n.get(k, 0) + 1
    return n


def _adapted(plan: _t.Any, gw: _t.Mapping[int, tuple],
             plan_wide: _t.Mapping[int, tuple]) -> set[str]:
    """The ``root|frame`` shares ``root_zeros`` holds on a terrain-adapted
    member's zero (#1726): they cannot move."""
    from .adapted_riders import ADAPTED_SRC
    touch = frozenset(getattr(plan, "adapted_frame_pids", ()) or ())
    out: set[str] = set()
    if not touch:
        return out
    for u in plan.units:
        for m in u.members:
            for p in m.parts:
                seat, g = plan_wide.get(p.pid), gw.get(p.pid)
                if (p.pid in touch and seat and len(seat) > 3 and seat[3] == ADAPTED_SRC
                        and g and g[0]):
                    out.add(group_key(unit_root(g[0]), str(u.id)))
    return out


def reduced(plan: _t.Any, gw: _t.Mapping[int, tuple], zeros: _t.Mapping[str, tuple],
            airside: _t.Mapping[str, tuple], plan_wide: _t.Mapping[int, tuple]
            ) -> dict[str, GroupSeat]:
    """``group root -> GroupSeat``: today's per-share zeros (``zeros``,
    ``root_zeros``; ``airside`` its ``airside_out``: key -> (zero, feet))
    reduced to one per group in the module doc's order."""
    size = _parts_by_share(plan, gw)
    fixed = _adapted(plan, gw, plan_wide)
    by_root: dict[str, list[str]] = {}
    for k in zeros:
        by_root.setdefault(k.rsplit("|", 1)[0], []).append(k)
    out: dict[str, GroupSeat] = {}
    for r, ks in by_root.items():
        ks.sort()
        held = [k for k in ks if k in fixed]
        air = [k for k in ks if k in airside]
        if held:
            k, src = max(held, key=lambda q: size.get(q, 0)), "shell"
        elif air:
            k, src = max(air, key=lambda q: (int(airside[q][1]), size.get(q, 0))), "airside"
        else:
            k, src = max(ks, key=lambda q: size.get(q, 0)), "dominant"
        out[r] = GroupSeat(float(zeros[k][0]), src)
    return out


def _standing(plan: _t.Any, gw: _t.Mapping[int, tuple], standing_m: float
              ) -> _t.Iterator[tuple[str, _t.Any]]:
    """``(group root, part)`` for every footed solid part of ``plan`` in a
    group standing within ``standing_m`` of its frame's ground (every part
    when ``standing_m`` is 0)."""
    for u in plan.units:
        for m in u.members:
            for p in m.parts:
                seat = gw.get(p.pid)
                if not seat or not seat[0] or not p.feet or getattr(p, "line", False):
                    continue
                if standing_m <= 0.0 or abs(float(p.base_y)) <= standing_m:
                    yield unit_root(seat[0]), p


def standing_roots(plan: _t.Any, gw: _t.Mapping[int, tuple],
                   standing_m: float = 0.0) -> frozenset:
    """The groups holding a STANDING part (:func:`_standing`): a group
    on the ground, as against one only riding others (a roof sign)."""
    return frozenset(r for r, _p in _standing(plan, gw, standing_m))


def median_ground(plan: _t.Any, gw: _t.Mapping[int, tuple], roots: _t.AbstractSet[str],
                  surface: _t.Any, band_m: float, contact_tol_m: float,
                  standing_m: float = 0.0) -> dict[str, GroupSeat]:
    """``group root -> GroupSeat`` for each of ``roots``: the median of
    ``ground - y`` over the ground-contact feet
    (``placement_motion.ground_contact_feet``) of its STANDING parts
    (:func:`_standing`), read on ``surface``.  A group with no standing part
    (a deck, a roof: it rides a carrier) or no foot reading ground is left
    out."""
    from .placement_motion import ground_contact_feet
    feet: dict[str, list] = {}
    for r, p in _standing(plan, gw, standing_m):
        if r in roots:
            feet.setdefault(r, []).extend(ground_contact_feet(p.feet, band_m, contact_tol_m))
    out: dict[str, GroupSeat] = {}
    for r, fs in sorted(feet.items()):
        zs = sorted(float(g) - float(y) for la, lo, y in fs
                    if (g := surface(float(la), float(lo))) is not None)
        if zs:
            out[r] = GroupSeat(zs[len(zs) // 2], "median_ground")
    return out


def seats(plan: _t.Any, gw: _t.Mapping[int, tuple], zeros: _t.Mapping[str, tuple],
          airside: _t.Mapping[str, tuple], plan_wide: _t.Mapping[int, tuple],
          counts: "dict | None" = None, *, surface: _t.Any = None,
          band_m: float = 0.0, contact_tol_m: float = 0.0,
          standing_m: float = 0.0,
          isolated: _t.Mapping[int, _t.Any] = {}) -> dict[str, GroupSeat]:
    """THE ONE ZERO OF EVERY GROUP: :func:`published` where the plan names
    the group, else :func:`reduced`, else the ISOLATED share's
    (``isolated``: part id -> ``isolated_seat.Share``), else (``surface``
    given) :func:`median_ground`; counted by source."""
    out = reduced(plan, gw, zeros, airside, plan_wide)
    # 11-13y (5) via 12-04b: a small isolated group keeps its lowest-foot
    # seat -- over a dominant-frame zero, never over a shell or pad one
    out.update(_isolated(gw, isolated, {r: s for r, s in out.items()
                                        if s.source in ("shell", "airside")}))
    out.update(published(plan))
    if surface is not None:
        left = {unit_root(s[0]) for s in gw.values() if s and s[0]} - set(out)
        out.update(median_ground(plan, gw, left, surface, band_m, contact_tol_m,
                                 standing_m))
    if counts is not None:
        for s in out.values():
            k = f"one_zero_groups_{s.source.split(':', 1)[0]}"
            counts[k] = counts.get(k, 0) + 1
    return out


def _isolated(gw: _t.Mapping[int, tuple], isolated: _t.Mapping[int, _t.Any],
              have: _t.Mapping[str, GroupSeat]) -> dict[str, GroupSeat]:
    """``group root -> GroupSeat`` of every group not in ``have`` that
    holds an isolated share: the zero of its largest share."""
    best: dict[str, tuple[int, float]] = {}
    for s in {id(s): s for s in isolated.values()}.values():
        a = s.anchor
        roots = {unit_root(gw[q][0]) for q in s.pids if gw.get(q) and gw[q][0]}
        if a.surface_z is None or len(roots) != 1:
            continue
        r = roots.pop()
        if r not in have and len(s.pids) > best.get(r, (0, 0.0))[0]:
            best[r] = (len(s.pids), float(a.surface_z) - float(a.y_zero))
    return {r: GroupSeat(z, "isolated") for r, (_n, z) in best.items()}


def own_group_carriers(over: _t.Sequence[tuple], root: "str | None",
                       standing: _t.AbstractSet[str],
                       root_of: _t.Callable[[_t.Any], "str | None"],
                       counts: "dict | None" = None) -> list:
    """``over`` (``placement_carrier.carriers_for``'s ``(candidate, why)``
    list) less every carrier of ANOTHER group, when the carried piece's
    group ``root`` STANDS on the ground (``standing``,
    :func:`standing_roots`): a member moves with its own group (12-04b
    (1)), never in a foreign group's file.  A piece of a group that only
    rides (a roof sign) keeps every carrier: it sits at its authored offset
    from the group it rides (spec section 7).  An emptied list leaves the
    piece its own body, which its group's zero then seats."""
    if not over or root is None or root not in standing:
        return list(over or ())
    keep = [o for o in over if root_of(o[0]) in (root, None)]
    if counts is not None and len(keep) < len(over):
        counts["one_zero_foreign_carrier_refused"] = \
            counts.get("one_zero_foreign_carrier_refused", 0) + len(over) - len(keep)
    return keep


def first_seat(record: _t.Any, root_of: _t.Callable[[_t.Any], "str | None"],
               one: dict, zeros: dict) -> None:
    """Rule 6 of the module doc, in place: each group of ``record``'s bodies
    with no zero yet takes the zero of its senior body there (most feet,
    then a ground body before an elevated one, then the first)."""
    seen: dict[str, _t.Any] = {}
    for b in record.bodies:
        r = root_of(b)
        if r is None or r in one or b.anchor.surface_z is None:
            continue
        k = (len(getattr(b, "feet", ()) or ()), not getattr(b, "elevated", False))
        if r not in seen or k > seen[r][0]:
            seen[r] = (k, b)
    for r, (_k, b) in seen.items():
        z = float(b.anchor.surface_z) - float(b.anchor.y_zero)
        one[r] = GroupSeat(z, "first_seat")
        zeros[group_key(r, ANY_FRAME)] = (z, 0.0)


def keyed(one: _t.Mapping[str, GroupSeat]) -> dict[str, tuple[float, float]]:
    """``one`` as ``open_frame_seat.group_zero``'s ``zeros`` map, every
    group's key spelled in :data:`ANY_FRAME` (pass ``frame=ANY_FRAME``)."""
    return {group_key(r, ANY_FRAME): (s.z0, 0.0) for r, s in one.items()}


def solo_keys(plan: _t.Any, gw: _t.Mapping[int, tuple]) -> set[str]:
    """The :func:`keyed` keys of the groups whose parts are ONE authored
    placement (#2060: a lone tilted object keeps its fitted plane)."""
    members: dict[str, set[str]] = {}
    for u in plan.units:
        for m in u.members:
            for p in m.parts:
                seat = gw.get(p.pid)
                if seat and seat[0]:
                    members.setdefault(unit_root(seat[0]), set()).add(str(m.id))
    return {group_key(r, ANY_FRAME) for r, ms in members.items() if len(ms) == 1}


def tag_of(reason: str) -> str:
    """The declared class a reason's :data:`OWN_SEAT` marker names, or ''."""
    s = str(reason)
    i = s.find(_OWN_SEAT_HEAD)
    return "" if i < 0 else s[i + len(_OWN_SEAT_HEAD):].split(" ", 1)[0]


def tagged(record: _t.Any, cls: str, take: _t.Callable[[_t.Any], bool],
           counts: "dict | None" = None) -> _t.Any:
    """``record`` with every body ``take`` accepts marked as keeping its own
    seat by declared class ``cls`` (:data:`CLASSES`), once; nothing moves
    and no file is renamed."""
    mark = OWN_SEAT.format(cls=cls, why=CLASSES[cls])
    out, n = [], 0
    for b in record.bodies:
        if not take(b) or tag_of(b.anchor.reason):
            out.append(b)
            continue
        out.append(_dc.replace(b, anchor=_dc.replace(b.anchor,
                                                     reason=f"{b.anchor.reason}{mark}")))
        n += 1
    if not n:
        return record
    if counts is not None:
        counts[f"one_zero_own_seat_{cls}"] = counts.get(f"one_zero_own_seat_{cls}", 0) + n
    return _dc.replace(record, bodies=tuple(out))
