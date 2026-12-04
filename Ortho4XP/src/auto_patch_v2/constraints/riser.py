"""THE RISER OF A LOWER LEVEL IS A DECLARED STEP (#1214 round 6; owner
RULINGS 2026-10-19ai, 2026-10-23b/c).

A lower level ``<block>/p<k>`` (``planar/low_level``, kind ``low_level``)
is held rigid at ``z = D + y_lo`` by its landing rows; its riser strip
``<block>/p<k>#strip`` is the object's own storey between it and the block.
No OTHER row may span that storey: a row naming a vertex of the lower level
and a vertex of the block's side of the riser (the block's own faces and
the strip's far edge) is withdrawn here, at the one site every generator's
rows pass (``constraints.assembly``).  That is the pad's 1 % ceiling and
plane read across the strip, and a road ribbon's grade rows where a
landside road crosses the riser: the free-road / pad-road rule puts a road
inside the lower level on the lower level, and a road CROSSING the riser
has its step there, listed as a #1138 site (``riser_road_sites``), never
holding the level's edge up.  MEASURED KMCI ``building26/b1`` (A/B replay):
with the rows kept, 832 pad rows were relaxed in stage 2 and 112 of the
lower level's 622 vertices stood up to 2.04 m over it where ``big_roads``
ribbons crossed the riser.

A STOREY SHELL'S LEVELS (#2062, spec ``2062-storey-shell-spec`` A2 (2)):
every level of a split-level building's storey pad (``planar/storey_pad``;
its landing record carries ``shell``) -- an UPPER level as well as a lower
one -- is held rigid by its own landing rows, its riser the object's
storey: a row spanning it is withdrawn the same way (the lot's pavement
ceiling and road grade rows read across a 6 m riser outranked the level's
landing rows, MEASURED LPHR arm: 520 -> 145 relaxed hard rows).  A non-shell
upper level (``planar/low_level`` ``plan_up``) is unchanged, but a level past a
unit's retaining wall (``planar/upper_level``: its record carries ``past_wall``
or ``split_at_wall``) is a declared step: the storey never tilts, the drop is
at the wall (owner RULINGS 2026-12-01i (3) and Q3).  An UPPER PAD's level
(``planar/group_up``, #2068: the pad under a unit's upper storey, held at
its unit block's datum + the storey) is a level of the same kind, and its
far side takes the road ARMS that climb to it too (the faces cut back
with ``storey_arm_pad``, the record's ``arms``; spec 2068 A1 (2) (c)): the
arm arrives under the level at the cap and its step at the rim is a
declared terrace joint, never a row holding the arm up to the level.

TWO LOWER LEVELS AT TWO FLOORS (#1306, RULINGS 2026-10-27h): a level's
extension (``planar/low_extent``) stands at the bottom of the objects on it,
so two levels of one group may stand at different floors with a riser
between; a row naming vertices of both is withdrawn the same way.
"""
from __future__ import annotations

import typing as _t

from ..model.constraints import Row
from ..model.planar import STRIP_SUFFIX, PlanarMap, face_vertex_set
from ..model.registries import GROUP_UP

__all__ = ["riser_sets", "riser_exempt", "upper_arm_sets", "LANDING_INPUT_PREFIX", "STATS"]

#: the last run's #1138 sites: the road refs whose rows crossed a riser
STATS: dict[str, _t.Any] = {}

#: the input ids a level's own landing rows carry
#: (``constraints/platform.landing_rows``) -- the one row that spans it (a
#: pad slice's too, B2: it stands at its held block's datum + its level)
LANDING_INPUT_PREFIX = ("low_level:", "landing:", "underside_level:")


def riser_sets(planar: PlanarMap) -> "tuple[frozenset[int], frozenset[int], dict[int, str]]":
    """``(low, high, road)``: the vertices of every lower level's (and every
    storey shell level's) own faces, the vertices of its block's faces and
    its strip's far edge, and the road ref of every vertex a groundside road
    face carries (for the #1138 site list)."""
    lands = getattr(planar.registries, "landings", {}) or {}
    lows = {ref: rec["block"] for ref, rec in lands.items()
            if rec.get("kind") == "low_level" or rec.get("shell")
            or rec.get("witness") == GROUP_UP or _at_wall(rec)}
    # B2 (RULINGS 2026-12-04f): a slice of a lower level is a lower level
    # of the same block, across the same riser
    from ..model.slice_levels import UNDERSIDE_KIND
    lows.update({ref: lows[rec["block"]] for ref, rec in lands.items()
                 if rec.get("kind") == UNDERSIDE_KIND and rec.get("block") in lows})
    if not lows:
        return frozenset(), frozenset(), {}
    blocks = set(lows.values())
    strips = {r + STRIP_SUFFIX for r in lows}
    low: set[int] = set()
    high: set[int] = set()
    strip: set[int] = set()
    road: dict[int, str] = {}
    for f in planar.faces.values():
        ref = str(f.ref)
        vs = face_vertex_set(planar, f)
        if ref in lows:
            low |= vs
        elif ref in blocks:
            high |= vs
        elif ref in strips:
            strip |= vs
        elif "road" in str(f.role):
            for v in vs:
                road.setdefault(v, ref)
    high |= strip - low
    high |= upper_arm_sets(planar)[1]
    return frozenset(low), frozenset(high - low), road


def riser_exempt(rows: list[Row], planar: PlanarMap, counts: dict) -> list[Row]:
    """``rows`` less every row spanning a lower level's riser (module
    docstring); the count and the road crossings go into ``counts``."""
    low, high, road = riser_sets(planar)
    floor = _level_floors(planar)
    if not (low and high) and not floor:
        return rows
    out: list[Row] = []
    n = 0
    sites: set[str] = set()
    for r in rows:
        vs = _named(r)
        if len(vs) < 2:
            out.append(r)
            continue
        src = getattr(r, "source", None)
        ins = getattr(src, "inputs", ()) or ()
        if ins and str(ins[0]).startswith(LANDING_INPUT_PREFIX):
            out.append(r)
            continue
        if (any(v in low for v in vs) and any(v in high for v in vs)) \
                or len({floor[v] for v in vs if v in floor}) > 1:
            n += 1
            for v in vs:
                if v in road:
                    sites.add(road[v])
            continue
        out.append(r)
    counts["riser_rows_withdrawn"] = n
    counts["riser_road_sites"] = len(sites)
    STATS["riser_road_sites"] = sorted(sites)
    return out


def _at_wall(rec: _t.Mapping) -> bool:
    """A level past a unit's retaining wall (``planar/upper_level``: a pad
    wholly past it, or the piece of a pad split at it): its riser is the
    wall's drop (owner RULINGS 2026-12-01i (3) and Q3: the storey stays
    flat at the authored level and the airside floor does not reach it)."""
    return bool(rec.get("past_wall") or rec.get("split_at_wall"))


def upper_arm_sets(planar: PlanarMap) -> "tuple[frozenset[int], frozenset[int]]":
    """``(level, arm)``: the vertices of every UPPER PAD's level and the
    vertices off it of the road arms that climb to it (``planar/group_up``
    record ``arms``) -- the two sides of the rim's declared step (spec 2068
    A1 (2) (c)); empty without an upper pad."""
    lands = getattr(planar.registries, "landings", {}) or {}
    ups = {r for r, rec in lands.items() if rec.get("witness") == GROUP_UP}
    arms = tuple(str(a) for r in ups for a in lands[r].get("arms", ()))
    if not ups or not arms:
        return frozenset(), frozenset()
    level: set[int] = set()
    arm: set[int] = set()
    for f in planar.faces.values():
        ref = str(f.ref)
        if ref in ups:
            level |= face_vertex_set(planar, f)
        elif "road" in str(f.role) and _is_arm(ref, arms):
            arm |= face_vertex_set(planar, f)
    return frozenset(level), frozenset(arm - level)


def _is_arm(ref: str, arms: tuple[str, ...]) -> bool:
    """``ref`` is one of ``arms`` or a planar piece of one (``<arm>#…``)."""
    return any(ref == a or ref.startswith(a + "#") for a in arms)


def _level_floors(planar: PlanarMap) -> dict[int, tuple[str, float]]:
    """``vertex -> its lower level's floor`` (``y_lo``; a pad slice's
    underside level, ``registries.underside_levels``) for the vertices of
    ONE floor only: a vertex two levels at different floors share (the
    riser's foot) is neither's."""
    lands = getattr(planar.registries, "landings", {}) or {}
    ys: dict[str, tuple[str, float]] = {
        ref: ("low", round(float(rec["y_lo"]), 1)) for ref, rec in lands.items()
        if rec.get("kind") == "low_level" and rec.get("y_lo") is not None}
    # B2 (RULINGS 2026-12-04f): every slice of a pad cut at its group's
    # underside levels is a floor of its own; the step between two is the
    # object's, never a pavement slope
    sliced = getattr(planar.registries, "underside_levels", None) or {}
    ys.update((ref, ("slice", round(float(y), 2))) for ref, y in sliced.items())
    if len(set(ys.values())) < 2:
        return {}
    seen: dict[int, set] = {}
    for f in planar.faces.values():
        y = ys.get(str(f.ref))
        head, _s, tail = str(f.ref).rpartition("#")
        if y is None and tail.isdigit() and head in sliced:
            y = ys[head]                                   # a slice's surplus piece
        if y is None:
            continue
        for v in face_vertex_set(planar, f):
            seen.setdefault(v, set()).add(y)
    return {v: next(iter(s)) for v, s in seen.items() if len(s) == 1}


def _named(r: Row) -> tuple[int, ...]:
    """The vertices a row names, whatever its kind."""
    if hasattr(r, "terms"):
        return tuple(int(v) for v, _c in r.terms)
    if hasattr(r, "group"):
        return tuple(int(v) for v in r.group)
    if hasattr(r, "a"):
        return (int(r.a), int(r.b))
    return (int(r.v),) if hasattr(r, "v") else ()
