"""THE SOFT BODIES OF A PLACEMENT JOIN BY §9, LAST (owner RULINGS 2026-12-03d,
#2382: "No need to split trees").

Stage 3 writes a body per placement x footprint group, so a plant object
authored as disconnected cards, or a placement of small props, wrote a file
per card or prop (MMUN 1.0.608: ``Cancun11_30`` 1,789 files).  After every
other pass -- the split bar (11-19j) included -- the bodies of one placement
made only of SOFT parts (``soft_group``: a group of cards or of parts with
no solid part) or of free lines join where §9 joins pieces
(``own_ground_coarsen.walk``: zeros within ``[placement] split_tol_m``,
within ``coarsen_reach_m`` in plan), the joined file at its senior body's
zero (``split_bar._senior``); each member moves by at most the tolerance.

Read last and only on such bodies, so no solid group's body, carrier,
senior or zero changes: a body that holds a solid part, carries a rider
(in its own placement or another), rides a carrier, shares a zero with
another placement (``split_bar._Links``: a family, the touch pass's shared
bodies) or whose seat is more than a zero (tilt, warp, band, MSL row,
bridge, a lift of its own) stays as it is.  So does a body the ISOLATED
seat placed (§9a, ``anchor.isolated``; owner RULINGS 2026-11-13y (4)/(5):
an isolated object "should seat individually" on its own lowest contact
feet, its shares merged only by that rule's own step) -- 12-03d narrows
12-02a's split by disconnection, not that seat.
"""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

from . import own_ground_coarsen as _ogc
from . import split_bar as _sb
from .placement_targets import _zero

__all__ = ["join_soft", "REASON"]

#: the joined body's reason
REASON = "soft bodies joined at {z:.2f} (RULINGS 2026-12-03d)"


def _free(b: _t.Any, soft: _t.AbstractSet[int]) -> bool:
    """A body made only of soft parts or free lines, seated by a zero alone."""
    pids = tuple(getattr(b, "pids", ()) or ())
    return (bool(pids) and all(p in soft for p in pids)
            and _zero(b) is not None and b.plan_box is not None
            and not b.merged_into and not b.bridge_of
            and not getattr(b.anchor, "isolated", "")
            and not getattr(getattr(b, "seat", None), "applied", False)
            and not getattr(b, "warp", ()) and getattr(b, "band", None) is None
            and getattr(b, "msl_z", None) is None)


def _joinable(ri: int, rec: _t.Any, frame: str, links: "_sb._Links",
              soft: _t.AbstractSet[int]) -> list[int]:
    """The record's bodies that may join (module doc)."""
    ridden = {str(b.merged_into) for b in rec.bodies if b.merged_into}
    return [j for j, b in enumerate(rec.bodies)
            if _free(b, soft) and str(b.new_resource) not in ridden
            and not links.held(ri, frame, rec, b)]


def join_soft(splits: _t.Sequence[_t.Any], plan: _t.Any, counts: dict, *,
              soft: _t.AbstractSet[int], tol_m: float, reach_m: float,
              cut_log: "_t.Mapping[int, tuple] | None" = None, write: bool = False,
              shared: _t.Iterable[tuple[str, int]] = ()) -> list:
    """``splits`` with each placement's soft bodies joined (module doc);
    ``soft`` the part ids read as soft or free."""
    from .placement_file import recut
    splits = list(splits)
    members = {m.id: (u, m) for u in plan.units for m in u.members}
    frames = [str(members[r.placement_id][0].id) if r.placement_id in members else ""
              for r in splits]
    links = _sb._Links(splits, frames, {(str(p), int(b)) for p, b in shared})
    cut_log = cut_log or {}
    names: dict[tuple[str, str], str] = {}
    for ri, rec in enumerate(splits):
        args = cut_log.get(ri)
        if len(rec.bodies) < 2 or rec.placement_id not in members or args is None:
            continue
        m = members[rec.placement_id][1]
        new = _join_record(ri, rec, m, frames[ri], links, soft, tol_m, reach_m)
        if new is None:
            continue
        out = recut(new, (args[0], True, args[2], args[3]), write, counts)
        if out is None:
            counts["soft_join_recut_refused"] = counts.get("soft_join_recut_refused", 0) + 1
            continue
        n = len(rec.bodies) - len(out.bodies)
        counts["soft_bodies_joined"] = counts.get("soft_bodies_joined", 0) + n
        _rename(names, frames[ri], rec, new, out)
        splits[ri] = out
    _sb._follow(splits, frames, names, counts)
    return splits


def _join_record(ri: int, rec: _t.Any, m: _t.Any, frame: str, links: "_sb._Links",
                 soft: _t.AbstractSet[int], tol_m: float, reach_m: float
                 ) -> "_t.Any | None":
    """``rec`` with its joinable bodies joined, ``None`` where none join."""
    idx = _joinable(ri, rec, frame, links, soft)
    if len(idx) < 2:
        return None
    bs = rec.bodies
    lift = {j: round(float(bs[j].lift_m or 0.0), 3) for j in idx}
    idx.sort(key=lambda j: (bool(bs[j].elevated), -len(bs[j].feet), j))
    joined: dict[int, _t.Any] = {}
    gone: set[int] = set()
    for lf in sorted(set(lift.values())):
        cand = [(j, _zero(bs[j]), tuple(bs[j].plan_box)) for j in idx if lift[j] == lf]
        for grp in _ogc.walk(cand, tol_m, reach_m) if len(cand) > 1 else ():
            if len(grp) < 2:
                continue
            js = [cand[g][0] for g in grp]
            k = _sb._senior(bs, js)
            z = _zero(bs[k])
            joined[k] = _sb._whole(rec, m, k, z, 0.0, idx=js, why=REASON.format(z=z))
            gone.update(j for j in js if j != k)
    if not joined:
        return None
    body = tuple(joined.get(j, b) for j, b in enumerate(bs) if j not in gone)
    return _dc.replace(rec, bodies=body)


def _rename(names: dict, frame: str, rec: _t.Any, new: _t.Any, out: _t.Any) -> None:
    """Each file the join retired -> the file its body is now written in."""
    by_id = {int(b.body_id): str(b.new_resource) for b in out.bodies}
    kept = {int(b.body_id) for b in new.bodies}
    for b in rec.bodies:
        if int(b.body_id) not in kept:
            continue
        to = by_id.get(int(b.body_id))
        if to and to != str(b.new_resource):
            names[(frame, str(b.new_resource))] = to
