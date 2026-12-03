"""THE SOFT GROUPS: a group of plants or of parts with no solid part is
written whole (owner RULINGS 2026-12-03d, #2382; narrows 2026-12-02a's
"split if disconnected").

The owner, verbatim: "No need to split trees".  Stage 3 makes a body of
every placement x footprint group, so a plant object authored as thousands
of disconnected cards -- or a placement of small props -- wrote one file per
card or prop (MMUN 1.0.608 after the free-line fix: ``Cancun11_30`` 1,789
files, ``vegetation1_01`` 1,711, ``vegetation2_01`` 1,250).

A group is SOFT when every part of it is

* not SOLID by the view's own law (``free_line.FreeLaw.solid``: under
  ``chain_min_height_m`` and not elevated), or
* a CARD: a solid component every triangle of which has a back face on the
  same three welded vertices -- a double-sided sheet, which encloses no
  volume (a tree or bush card, a canopy leaf).  MEASURED on MMUN: every
  component of the four ``vegetation*`` objects is one; the props of
  ``Cancun11_30`` 5 %, the taxi signs none.

Told from geometry only, never a name.  The object stage reads a soft group
as it reads the free lines of a placement made wholly of them: in no group
(no group zero, no group anchor) and under ONE shared file key, so §9's
coarsening joins its pieces where their own ground agrees
(``own_ground_coarsen``).  The footprint view itself is unchanged.
"""
from __future__ import annotations

import typing as _t

import numpy as np

__all__ = ["card_components", "soft_pids"]


def card_components(geom: _t.Any, comps: _t.Sequence[_t.Any]) -> np.ndarray:
    """Per component of ``geom`` (``obj8.solid_components``), whether it is
    a CARD (module doc): every triangle twinned by a triangle on the same
    three vertices, welded to the millimetre as the components are."""
    n = len(comps)
    out = np.zeros(n, dtype=bool)
    if not n or not geom.solid.shape[0]:
        return out
    _u, canon = np.unique(np.round(geom.vertices, 3), axis=0, return_inverse=True)
    t = np.sort(np.asarray(canon).reshape(-1)[geom.solid], axis=1)
    _x, inv, cnt = np.unique(t, axis=0, return_inverse=True, return_counts=True)
    twinned = cnt[np.asarray(inv).reshape(-1)] >= 2
    for k, c in enumerate(comps):
        idx = getattr(c, "idx", None)
        out[k] = idx is not None and len(idx) > 0 and bool(twinned[idx].all())
    return out


def _cards_of(path: str) -> "np.ndarray | None":
    """The card flags of the OBJ8 at ``path``, once per file version inside
    the object stage's memo scope; ``None`` where it does not parse."""
    from . import obj8_memo as _memo

    def read(p: str) -> "np.ndarray | None":
        try:
            g = _memo.parse(p)
        except (OSError, ValueError):
            return None
        return card_components(g, _memo.components(g))
    try:
        return _memo.per_file(path, "cards", read)
    except OSError:
        return None


def soft_pids(plan: _t.Any, groups: _t.Mapping[int, int],
              solid: _t.Callable[[_t.Any], bool],
              cards_of: "_t.Callable[[_t.Any], np.ndarray | None] | None" = None
              ) -> frozenset[int]:
    """The part ids of every SOFT group of ``groups`` (part id -> group id,
    ``footprint_view.plan_groups``; free lines excluded).  ``solid`` is the
    view's solid test per part; ``cards_of(member)`` the member's card flag
    per component (default: its authored OBJ8, ``placement_cut.
    pristine_path``), read only for a member holding a solid part of a
    group not yet refused."""
    from .footprint_view import FREE
    if cards_of is None:
        from .placement_cut import pristine_path

        def cards_of(m: _t.Any) -> "np.ndarray | None":
            return _cards_of(pristine_path(m))
    hard: set[int] = set()
    seen: set[int] = set()
    flags: dict[int, "np.ndarray | None"] = {}
    for u in plan.units:
        for m in u.members:
            for p in m.parts:
                g = groups.get(p.pid, FREE)
                if g == FREE:
                    continue
                seen.add(g)
                if g in hard or not solid(p):
                    continue
                if id(m) not in flags:
                    flags[id(m)] = cards_of(m)
                f = flags[id(m)]
                if f is None or not 0 <= p.comp < len(f) or not f[p.comp]:
                    hard.add(g)
    soft = (seen - hard) - _under_hard(plan, groups, seen - hard)
    return frozenset(q for q, g in groups.items() if g in soft)


def _under_hard(plan: _t.Any, groups: _t.Mapping[int, int], soft: set[int]) -> set[int]:
    """The soft groups an ELEVATED part of another group stands over (its
    plan box meets theirs; elevated: the plan found it no ground feet,
    ``Part.feet``), or any part of another group touches (the plan's
    contact graph pairs them): a plinth, a slab or a prop such a part
    rests on stays its own group, so no solid group's carrier or zero
    moves (PHLI ``nss-fuel-8``: a 5 m tank on a one-part soft slab).  A
    footed part stands on its own ground and carries nothing over: a tree
    beside a hangar stays soft."""
    from .footprint_view import FREE
    if not soft:
        return set()
    import shapely
    sb, sg, hb = [], [], []
    for u in plan.units:
        for m in u.members:
            for p in m.parts:
                g = groups.get(p.pid, FREE)
                if g == FREE:
                    continue
                b = p.box
                if g in soft:
                    sb.append(shapely.box(b[1], b[0], b[3], b[2]))
                    sg.append(g)
                elif not p.feet:
                    hb.append(shapely.box(b[1], b[0], b[3], b[2]))
    out: set[int] = set()
    if hb and sb:
        i, _j = shapely.STRtree(hb).query(sb, predicate="intersects")
        out |= {sg[k] for k in set(i.tolist())}
    for a, b in getattr(plan, "contacts", ()) or ():
        ga, gb = groups.get(a, FREE), groups.get(b, FREE)
        if FREE in (ga, gb) or (ga in soft) == (gb in soft):
            continue
        out.add(ga if ga in soft else gb)
    return out
