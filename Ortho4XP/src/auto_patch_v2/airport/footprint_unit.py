"""§16g THE FOOTPRINT UNIT (owner RULINGS 2026-09-13bo, interviewed;
spec ``object-placement-spec.md`` §16g).

Owner: *"Regarding bridge family, we can't rely on naming conventions
across all airports.  We always want to keep objects covering the same
footprint together when changing their seat.  Objects separated by
lateral space, e.g. separate buildings, can move vertically independent
of other buildings.  Only time we allow actually cutting objects apart is
for things like very long connecting pieces like the elevated rail at
HECA which would require two buildings kilometers apart to be at the same
elevation."*

ONE rule replaces every family derivation of 2026-09-13: §16e (3)'s row /
ring / footprint-contact / NAME attempts, §16f (1)'s shared-authored-datum
condition (overlap alone binds) and §16f (4)'s partition by pad (a unit
spanning two pads takes ONE datum by the priority rule).  §16f (7) — a
large terminal cluster is one unit on one pad, the apron flattened around
it (design ``§30 (4)``) — is this law's design-surface side and stands.

The derivation itself is ``placement_family._clusters``, asked at
``[placement] footprint_touch_m`` (0.5 m) instead of the millimetres of
``contact_eps_m``, with ``min_members=1`` so two bodies of ONE member bind
as readily as a deck and its piers.  ONE derivation, three readers: this
module, ``planar/cluster.plan_clusters`` (the design surface's cluster,
read off the pack partition before the object stage exists) and §16f's own
census.
"""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

from . import anchor_rule as _ar
from . import placement_boxes as _pb
from .placement_contact import _polys_touch, m_per_deg_exact, ring_metres
from .footprint_connector import (CONNECTOR_BOXES_MAX, ClusterTopology,
                                  PlanConnector, _is_connector,
                                  _near_index, _span_m,
                                  authored_unit_census, authored_units,
                                  cluster_topology, connectors_of_cluster,
                                  contact_graph)
from .placement_family import (FAMILY_CONTACTS_MAX, Family, _all_on_pavement,
                               member_is_bridge_deck, member_is_deck,
                               _clusters, _contacts_of, _median,
                               bodies_of_plan, cluster_plane, pad_plurality,
                               union_area_m2)
from .hung_wall_seat import WALL_TOP_PLATE
from .open_frame_seat import UNIT_FREE_PLATES, WALLED_SRC, walled_unit_zero
# §16g (3)/(11) THE UNIT CARRY AND THE UNIT'S CONTENTS live in
# ``footprint_carry`` (issue #303: this file passed the 1,500-line split
# point again); re-exported here, the names every caller and test reads.
# No cycle: ``footprint_carry`` reads a plan already seated, never this
# module, so it imports with the rest.
from .footprint_carry import (  # noqa: F401
    CONTENTS_SEAT, UNIT_CARRY, UNIT_CARRY_BOXES_MAX, UnitCarry,
    _is_connector_row, is_connector_length)

__all__ = ["UNIT_REASON", "UNIT_CARRY", "UnitCarry", "VIADUCT_SRC",
           "PlanConnector", "ClusterTopology"]


#: §16g's own counts key prefix, so the census can tell a §16g unit from
#: a §16f family in a plan written by either tree.
UNIT_REASON = "§16g unit"

#: owner RULINGS 2026-10-03e (#290): the seat source a UNIT'S VIADUCT
#: body is written with (``seat_viaducts``) — the unit's level, carried
#: by every piece of the viaduct as one rigid unit.
VIADUCT_SRC = "viaduct"


def _is_deck_member(st: _t.Any) -> bool:
    """§16e (2): does this staged member carry a DECK?  The same test
    ``bridge_family.deck_prints`` uses (``deck_kind`` flag / signature),
    widened by ``deck_ring`` for a member the signature pass named
    without re-parsing."""
    return member_is_deck(getattr(st, "m", None))


def cluster_zero_allowed(forced: _t.Sequence[int], st: _t.Any,
                         box: _t.Any, cands: _t.Sequence[_t.Any],
                         reach_m: float, counts: dict,
                         over: "_t.Callable[[], _t.AbstractSet[int]] | None"
                         = None) -> list[int]:
    """§16g (4) (owner RULINGS 2026-09-13bu item 4): MAY THIS BODY TAKE
    §16c (7)'s CLUSTER ZERO without asking the carrier search?

    Not if it is FOOTLESS, and not from a cluster member standing more
    than ``coarsen_reach_m`` away in plan.  KCLT's
    ``Charlotte_Airport_001_ALB`` is a pure roof resource (authored
    y 2.10 … 33.64, nothing at ground) spread over the whole 1.7 km
    hangar district; the short-circuit handed each of its 28 footless
    bodies a zero from anywhere in its rigid cluster — ``__b16`` rode
    ``007_ALB__b11`` at 221.20 over a hangar standing at 216.03.  A body
    with FEET has its own ground to check the cluster against (§16c (7)'s
    ``bind_ground_m``); a footless one has none, so it must ask what it
    actually stands over.

    THE TEST AS BUILT IS THE DISTANCE ALONE, applied to every member —
    a DEVIATION from 13bu item 4's parenthetical ("the short-circuit does
    not apply to footless members"), reported not decided.  Withdrawing
    it from every footless member outright was measured and REFUTED: it
    costs nothing at the owner's sites (KCLT's `001_ALB` comes out 78
    bodies either way against 27 before) and it breaks §14 (1)'s rigid
    span — a footless deck ABUTTING its footed building, zero metres
    away, stopped riding that building's anchor and was cut in two by
    §16a (1) (`test_a_footless_deck_abutting_a_footed_building_rides_its
    _anchor`).  The defect 13bu names is a zero chosen 1.7 km away, and
    the distance is what names it."""
    out = list(forced)
    if not out or reach_m <= 0.0 or box is None:
        return out
    keep = [q for q in out if _pb.box_gap_m(box, cands[q].box) <= reach_m]
    if not keep:
        counts["cluster_zero_refused_footless_or_far"] = \
            counts.get("cluster_zero_refused_footless_or_far", 0) + 1
        return keep
    # #610: A PIECE THAT STANDS OVER A BUILDING IS THAT BUILDING'S.  The
    # distance test admits any cluster member within the reach, and a roof
    # resource authored over a whole hangar district binds into ONE rigid
    # cluster by contact: KCLT's `001_ALB` roof over `005_ALB` b0 (214.89)
    # rode `007_ALB` b8 at 222.37, 7.5 m up, 40 m away.  ``over`` names the
    # footed candidates the piece stands over in plan (§15 (1)(a)'s own
    # relation) and ``touches`` whether the piece itself is in ε-contact
    # with a cluster member.  Where it stands over some footed body, none
    # of them in its cluster, and touches no member — its membership was
    # its source body's, not its own — the cluster is not what holds it up
    # and the carrier search, which ranks exactly those, decides.  A piece
    # over nothing footed (a deck abutting its building), or one that
    # touches its cluster, keeps the short-circuit.
    under = over() if over is not None else None
    if under:
        mine = [q for q in keep if q in under]
        if not mine:
            counts["cluster_zero_refused_stands_over_other"] = \
                counts.get("cluster_zero_refused_stands_over_other", 0) + 1
            return []
        keep = mine + [q for q in keep if q not in under]
    return keep


# ── §16g (1) PLAN-WIDE (owner RULINGS 2026-09-13bw) ──────────────────────

@_dc.dataclass(frozen=True)
class PlanUnit:
    """One FOOTPRINT UNIT of the WHOLE plan (§16g (1) as ruled in 13bw).

    Round 1 derived the unit inside the per-``Unit`` loop, because that is
    where PASS 1's staged bodies exist — and 13bw ruled that a
    CONSTRUCTION ARTEFACT, not the law: OTHH's `Bridge_02` / `Bridge_03`
    came out at 1.52 / 1.93 m of spread precisely because their deck,
    piers and clutter are authored on rows that fall in different plan
    ``Unit``s and each pass could only see its own.

    So the relation is derived from the PLAN, before any unit is staged:
    the bodies are ``placement_family.bodies_of_plan``'s (§9's own body
    law, the ONE derivation) and the chaining is
    ``placement_family._clusters``'s, asked over every body of every unit
    at once.  What each pass then does is LOOK UP the datum this unit was
    given — one zero across plan units by construction."""

    id: str
    #: ``(unit, member, body)`` keys of its bodies
    bodies: tuple[tuple[int, int, int], ...]
    #: every PART id it holds — the join a staged candidate is mapped by
    pids: frozenset[int]
    members: tuple[str, ...]
    boxes: tuple[tuple[float, float, float, float], ...]
    area_m2: float
    #: §16g (7) (2) THE DECK GUARD (owner RULINGS 2026-09-14c item 1): the
    #: PART IDS of the bodies whose FOOTPRINT POLYGONS touch a deck
    #: member's ring in this unit — the only bodies a deck lends its datum
    #: to.  Empty where the unit holds no deck.  Before the guard a deck
    #: reached by a BOX chain handed 96.20 to 1,509 HECA bodies, six
    #: buildings among them 4.0-5.3 m off their own pads (14g).
    deck_pids: frozenset[int] = frozenset()
    #: the deck member's own datum and name, or ``None``
    deck: "tuple[float, str] | None" = None


class _PShim:
    """A plan body dressed as the candidate :func:`_clusters` reads."""

    __slots__ = ("member", "part_boxes", "box", "body_class", "key", "pids",
                 "resource", "rings", "walled", "base_y", "footed")

    def __init__(self, seq, key, boxes, pids, resource, rings=(), walled=True,
                 base_y=None, footed=True):
        self.member = seq            # a UNIQUE id per body: the chaining
        self.key = key               # is plan-wide, so "member" may not
        self.pids = pids             # collapse two bodies of one member
        self.resource = resource
        self.part_boxes = boxes
        #: §16g (7) (1): this body's component FOOTPRINT POLYGONS
        self.rings = tuple(rings)
        self.box = _pb.hull_of(boxes)
        self.body_class = ""
        #: §16g (10) (4): this body has WALLS and may LINK a unit
        self.walled = bool(walled)
        #: S6: the body's lowest AUTHORED y (its own zero frame) — a body
        #: authored below grade is never CONTENTS (§48 (1) (d))
        self.base_y = base_y
        #: 27a: the body has a ground-contact component (feet); an
        #: unfooted leaf is an elevated sheet (roof / upper floor)
        self.footed = bool(footed)


def plan_units(plan: _t.Any, touch_m: float,
               contents_min_fraction: float = 0.0,
               sheet_chain_min_fraction: float = 0.0) -> list[PlanUnit]:
    """§16g (1) PLAN-WIDE: every footprint unit of ``plan``, chained
    across placement ``Unit``s.  A body touching nothing is its own unit
    and is NOT returned — it seats alone (§16c) — unless S6 finds
    CONTENTS inside it (:mod:`contents`)."""
    return plan_units_and_connectors(
        plan, touch_m, 0.0,
        contents_min_fraction=contents_min_fraction,
        sheet_chain_min_fraction=sheet_chain_min_fraction)[0]


def _welded_to_building(i: int, cl: _t.Sequence[int], shims: _t.Sequence[_PShim],
                        plan: _t.Any, m: _t.Any, touch_m: float) -> bool:
    """§2 (5): does unit ``cl`` hold a WALLED NON-DECK body standing
    mostly (over half its footprint) outside deck member ``m``'s ring —
    a building, not the deck's own pier?  A body with no ring is not
    read (no evidence either way)."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    ring = getattr(m, "deck_ring", None) or ()
    shade = getattr(m, "deck_shade_ring", None) or ()
    outer = [tuple(ring)] if len(ring) >= 3 else [p[0] for p in shade if p and len(p[0]) >= 3]
    if not outer:
        return False
    ml, mo = m_per_deg_exact(shims[i].box[0])
    D = unary_union([Polygon([(a * ml, b * mo) for a, b in r]).buffer(0.0) for r in outer])
    if D.is_empty:
        return False
    Dt = D.buffer(max(touch_m, 0.0))
    for j in cl:
        if j == i or not shims[j].walled:
            continue
        ui, mi, _gi = shims[j].key
        if member_is_deck(plan.units[ui].members[mi]):
            continue
        ps = [Polygon([(a * ml, b * mo) for a, b in r]).buffer(0.0)
              for r in (shims[j].rings or ()) if len(r) >= 3]
        ps = [p for p in ps if not p.is_empty]
        if not ps:
            continue
        mine = unary_union(ps)
        if mine.area > 0.0 and mine.difference(Dt).area > 0.5 * mine.area:
            return True
    return False


def _deck_lending(cl: _t.Sequence[int], shims: _t.Sequence[_PShim],
                  plan: _t.Any, touch_m: float, connector_span_m: float,
                  counts: "dict | None"
                  ) -> "tuple[frozenset[int], tuple[float, str] | None]":
    """§16g (7) THE DECK GUARD (owner RULINGS 2026-09-14c item 1): WHICH
    bodies of this unit may take a deck member's datum?

    Only those whose FOOTPRINT POLYGONS touch the deck's own footprint.
    §16g (2) gave a deck's zero to its whole unit, and with the unit
    chained on PART BOXES that unit was `fu:38:20` — 978 bodies over
    2,471 m standing on 136 pads that span 34.8 m — so `T3_road.obj`'s
    rail deck handed 96.20 to 1,509 HECA bodies: six buildings 4.0-5.3 m
    above their own pads and the terminal at 30.1279552, 31.403143
    +23.70 m (14g).  §16g (7) (1)'s polygon chain breaks most of that
    hop; the guard is what makes the rest impossible AND VISIBLE, and it
    is counted (``deck_datum_lent_to``) so a census can see whom a deck
    reached.

    A CONNECTOR NEVER LENDS (§16g (7) (2)): a body long enough to be the
    rail is its own body, and neither unit takes its deck.

    A WELDED DECK LENDS NO DATUM (issue #14; ``welded-deck-spec.md`` §2
    (5)).  The guard is confined to units whose walled members are the
    deck's OWN — a bridge's piers, standing under its ring.  A deck by
    §1 (``Member.deck_shade_ring`` stamped) inside a unit holding a walled
    non-deck body that stands mostly OUTSIDE its ring — a BUILDING — is a
    rider: it lends nothing (counted ``deck_lender_refused_welded``) and
    the unit keeps the pad plurality (17t).  Without this, OTHH unit:85's
    kerb bodies would re-seat to the road under the deck the day the pad
    leaves it."""
    decks = []
    for i in cl:
        ui, mi, _gi = shims[i].key
        m = plan.units[ui].members[mi]
        dz = getattr(m, "deck_datum_z", None)
        if dz is None:
            continue
        if (connector_span_m > 0.0
                and _span_m(shims[i].part_boxes) >= connector_span_m):
            if counts is not None:
                counts["deck_lender_refused_connector"] = \
                    counts.get("deck_lender_refused_connector", 0) + 1
            continue
        if (getattr(m, "deck_shade_ring", None)
                and _welded_to_building(i, cl, shims, plan, m, touch_m)):
            if counts is not None:
                counts["deck_lender_refused_welded"] = \
                    counts.get("deck_lender_refused_welded", 0) + 1
            continue
        decks.append((i, float(dz), m.resource.rsplit("/", 1)[-1],
                      getattr(m, "deck_ring", None)))
    if not decks:
        return frozenset(), None
    i0, dz, name, ring = sorted(decks)[0]
    ml, mo = m_per_deg_exact(shims[i0].box[0])
    theirs = [ring_metres(ring, ml, mo)] if ring and len(ring) >= 3 else []
    theirs += [ring_metres(r, ml, mo) for r in (shims[i0].rings or ())
               if len(r) >= 3]
    lent: set[int] = set(shims[i0].pids)
    n = 1
    for i in cl:
        if i == i0:
            continue
        mine = [ring_metres(r, ml, mo) for r in (shims[i].rings or ())
                if len(r) >= 3]
        if not theirs or not mine or _polys_touch(mine, theirs, touch_m):
            lent.update(shims[i].pids)
            n += 1
    if counts is not None:
        counts["deck_datum_lent_to"] = counts.get("deck_datum_lent_to", 0) + n
        counts["deck_units"] = counts.get("deck_units", 0) + 1
        counts["deck_unit_bodies"] = counts.get("deck_unit_bodies", 0) + len(cl)
    return frozenset(lent), (dz, name)


def plan_units_and_connectors(plan: _t.Any, touch_m: float,
                              connector_span_m: float,
                              counts: "dict | None" = None,
                              chain_min_height_m: float = 0.0,
                              contents_min_fraction: float = 0.0,
                              sheet_chain_min_fraction: float = 0.0,
                              cut: _t.AbstractSet[int] = frozenset(),
                              pool: _t.Any = None
                              ) -> "tuple[list[PlanUnit], list[PlanConnector]]":
    """§16g (1) PLAN-WIDE with §16g (6)'s CONNECTOR reading.

    THE PARTITION IS UNCHANGED — the units are exactly the ones §16g (1)
    already derived, and an identified connector STAYS IN ITS UNIT for the
    census (§16g (6) (2): "still chained for the purpose of the unit
    census").  What the connector reading adds is a question asked of each
    LONG body inside its own unit: **is this body the link?**  Remove it
    and see what its unit falls into.

    * The remainder breaks into two or more COMPONENTS and the body's two
      hull ends touch two DIFFERENT ones — it CONNECTS them.  "Two
      different units" can only ever mean this: a body that chains two
      groups makes them one unit by existing, so the partition WITH it in
      can never witness the split.
    * The remainder stays connected and the body touches it at ONE end
      only, with nothing within ``connector_span_m`` of the other — it
      connects that unit to open ground (the HECA elevated rail running
      off the terminal).
    * Anything else — every contact into one component, or a free end with
      a unit inside the reach — is a MEMBER however long it is.  That is
      13cn's correction and the SPJC viaduct.

    Held to the LONG bodies (``connector_span_m``), so the cost is one
    sub-clustering per long body and nothing at all when the law is
    disarmed.

    §16g (10) (4) ONLY A WALLED BODY LINKS A UNIT (owner RULINGS
    2026-09-14ah).  The same rule the design surface's ``plan_clusters``
    applies to its clusters, applied to the UNIT — they are one relation
    (§16g (9) ONE POPULATION) and a leaf rule that held on one side only
    would be two populations again.

    S6 CONTENTS (spec ``pack-read-once-fast-spec.md`` §F.2, issue #30,
    #10): a LEAF whose footprint lies inside a walled host (``[placement]
    contents_min_fraction`` of it, the host widened by ``touch_m``) JOINS
    that host's unit — its pids and bodies, never its boxes, so the unit's
    datum is its hosts' alone (F.4) — and a walled body that chains with
    nothing becomes a unit of its own when it holds contents.  The chain,
    the connector reading and the design surface's clusters are computed
    over the walled bodies exactly as before; contents are attached to
    the result and link nothing.  0 disarms.  MEASURED at HECA: with the design
    cluster resolved but the unit still chaining through slabs, the T3
    terminal stayed in ``fu:38:23@cluster_pad`` — 52 members on one datum
    — and its body sat 7.50 m above its own ground.  A body whose tallest
    component's ``Part.height_m`` is under ``chain_min_height_m``, or
    whose member the plan already calls a DECK, is its own unit.  0
    disarms; a plan carrying no height at all does not apply it and the
    count says so (``unit_chain_no_height``).

    A SPANNING SHEET CHAINS (owner RULINGS 2026-09-27a (1), issue #69):
    a non-deck leaf overlapping TWO or more walled bodies' footprints by
    ``sheet_chain_min_fraction`` of the smaller footprint LINKS them and
    joins their unit — :mod:`sheet_chain`, the one derivation
    ``plan_clusters`` asks too.  Over one body it stays a leaf (and may
    still be CONTENTS).  0 disarms.

    THE CUT CONNECTORS (unit-platform spec §2, owner RULINGS 2026-09-28a
    (2)): ``cut`` is the part-id set of every connector the plan's ONE
    verdict (``footprint_connector.solid_connectors``) calls NOT solid.  A
    body carrying one of them neither chains, links as a sheet, nor rides
    as contents — it is cut out of its chain exactly as
    ``plan_clusters`` cuts it, so the rail no longer makes HECA's T2 and
    T3 one unit.  Empty = every body chains as before (a plan with no
    stamped verdict).

    ``pool`` (``airport/pool.WorkPool``, issue #362) reads the spanning
    sheets' overlaps and a large cluster's contact sweep; units and
    connectors are the ones no pool gives."""
    if touch_m <= 0.0 or not getattr(plan, "units", ()):
        return [], []
    bodies, _of_pid = bodies_of_plan(plan)
    parts_of = {p.pid: p for u in plan.units for m in u.members
                for p in m.parts}
    any_height = any(float(getattr(q, "height_m", 0.0)) > 0.0
                     for q in parts_of.values())
    shims: list[_PShim] = []
    for key, pids in sorted(bodies.items()):
        ui, mi, _gi = key
        # #2099 P5b: a WALL-TOP PLATE keeps its §16e datum and is no unit
        # member -- a pad it touches would lend it the pad's zero; #2120 R2
        # W5: nor is a RETAINING wall's (16k, 14a (2): a wall never chains a
        # building; its plate is never another frame's zero)
        kind = getattr(plan.units[ui].members[mi], "plate_kind", "")
        if kind == WALL_TOP_PLATE or kind in UNIT_FREE_PLATES:
            if counts is not None:
                k = f"unit_members_left_{'wall_top' if kind == WALL_TOP_PLATE else kind}"
                counts[k] = counts.get(k, 0) + 1
            continue
        live = [parts_of[q] for q in pids
                if q in parts_of and not parts_of[q].line]
        bx = [q.box for q in live]
        if bx:
            tall = max((float(getattr(q, "height_m", 0.0)) for q in live),
                       default=0.0)
            walled = (chain_min_height_m <= 0.0 or not any_height
                      or (tall >= chain_min_height_m
                          and not member_is_bridge_deck(       # 10-22b
                              plan.units[ui], plan.units[ui].members[mi])))
            shims.append(_PShim(len(shims), key, bx, frozenset(pids),
                                plan.units[ui].members[mi].resource,
                                tuple(r for q in live
                                      for r in getattr(q, "rings", ())
                                      if len(r) >= 3), walled,
                                base_y=min(float(q.base_y) for q in live),
                                footed=any(getattr(q, "feet", ()) for q in live)))
    if len(shims) < 2:
        return [], []
    # §16g (10) (4): the chain runs over the WALLED bodies alone; a LEAF
    # is its own unit, seated on its own ground or its carrier.  §2: a
    # CUT connector is neither — it is out of the chain altogether.
    gone = ({i for i, q in enumerate(shims) if q.pids & cut}
            if cut else set())
    walled_ix = [i for i, q in enumerate(shims) if q.walled and i not in gone]
    leaves = [i for i, q in enumerate(shims)
              if not q.walled and i not in gone]
    if counts is not None and cut:
        counts["unit_connectors_cut_out"] = len(gone)
    if walled_ix:
        sub = [shims[i] for i in walled_ix]
        clusters, _adj = _clusters(sub, touch_m, min_members=1, counts=counts)
        clusters = [[walled_ix[k] for k in cl] for cl in clusters]
    else:
        clusters, _adj = [], {}
    # §16g (10) (4) AMENDED (RULINGS 2026-09-27a (1)): a SPANNING SHEET
    # links the walled bodies it overlaps and joins their unit; a walled
    # body it links that chained with nothing enters the unit with it
    links: list = []
    if sheet_chain_min_fraction > 0.0 and leaves and len(walled_ix) >= 2:
        from .sheet_chain import merge_by_sheets, sheet_links
        _ml, _mo = m_per_deg_exact(shims[walled_ix[0]].box[0])
        links = sheet_links(
            shims, walled_ix, leaves, sheet_chain_min_fraction,
            is_deck=lambda i: member_is_bridge_deck(           # 10-22b
                plan.units[shims[i].key[0]],
                plan.units[shims[i].key[0]].members[shims[i].key[1]]),
            is_footed=lambda i: shims[i].footed,
            ml=_ml, mo=_mo, counts=counts, prefix="unit_", pool=pool,
            top_y=lambda i, _s=shims, _p=parts_of: _top_y(_s[i].pids, _p))
        if links:
            clusters = [cl for cl in merge_by_sheets(clusters, links)
                        if len(cl) >= 2]
            _sheets = {s for s, _b in links}
            leaves = [i for i in leaves if i not in _sheets]
    # NO BACKFILL: a body that chains with nothing has never been a
    # PlanUnit here (``_clusters`` drops the singletons) and is seated on
    # its own ground by the default path — which is exactly what §16g
    # (10) (4) says a LEAF must be.  Adding singleton units would be a
    # second change riding on this one.
    if counts is not None:
        counts["unit_leaf_bodies"] = len(leaves)
        counts["unit_chain_no_height"] = 0 if any_height else 1
    # every body that is IN a unit: the "nothing at the other end" test is
    # about the whole plan, not about the connector's own unit (a rail
    # ending 50 m short of the NEXT building connects two things).  The
    # index is built ONCE (RULINGS 2026-09-14e).
    index = (_near_index([i for cl in clusters for i in cl], shims)
             if connector_span_m > 0.0 else None)
    # S6 CONTENTS (issue #30 / #10): attached AFTER the chain, so no leaf
    # can link two units and the connector index above is the walled one
    contents: dict[int, int] = {}
    singles: list[int] = []
    freed: list[list[int]] = []
    if contents_min_fraction > 0.0 and leaves and walled_ix:
        from .contents import attach_contents
        ml, mo = m_per_deg_exact(shims[walled_ix[0]].box[0])
        contents, singles = attach_contents(
            shims, clusters, walled_ix, leaves, touch_m,
            contents_min_fraction, counts,
            is_deck=lambda i: member_is_bridge_deck(           # 10-22b
                plan.units[shims[i].key[0]],
                plan.units[shims[i].key[0]].members[shims[i].key[1]]),
            base_y=lambda i: shims[i].base_y, ml=ml, mo=mo,
            deck_verdict=lambda i: member_is_deck(
                plan.units[shims[i].key[0]].members[shims[i].key[1]]),
            stands_free=_rider_witness(plan, shims, ml, mo),     # 13r
            freed=freed)
    held: dict[int, list[int]] = {}
    for i, k in sorted(contents.items()):
        held.setdefault(k, []).append(i)
    out: list[PlanUnit] = []
    conns: list[PlanConnector] = []
    conn_keys: set = set()
    hosts = [(k, list(cl)) for k, cl in enumerate(clusters)]
    hosts += [(-1 - s, [s]) for s in singles]
    for k, cl in hosts:
        boxes = [b for i in cl for b in shims[i].part_boxes]
        uid = (f"fu:{shims[cl[0]].key[0]}:{cl[0]}" if k >= 0
               else f"fu:{shims[cl[0]].key[0]}:{cl[0]}/host")
        full = cl + held.get(k, [])
        deck_pids, deck = _deck_lending(full, shims, plan, touch_m,
                                        connector_span_m, counts)
        out.append(PlanUnit(
            id=uid,
            bodies=tuple(shims[i].key for i in full),
            pids=frozenset().union(*(shims[i].pids for i in full)),
            members=tuple(sorted({shims[i].resource for i in full})),
            # F.4: the datum is the HOSTS' — contents add no box
            boxes=tuple(boxes), area_m2=union_area_m2(boxes),
            deck_pids=deck_pids, deck=deck))
        if connector_span_m <= 0.0 or k < 0:
            continue
        conns.extend(connectors_of_cluster(cl, uid, shims, touch_m,
                                           connector_span_m, index, pool))
    out.extend(_rider_units(freed, shims))
    return out, conns


def _rider_units(freed: _t.Sequence[_t.Sequence[int]],
                 shims: _t.Sequence[_PShim]) -> list[PlanUnit]:
    """owner RULINGS 2026-11-13r (#2053): each rider the witness freed is a
    unit of its OWN (``fu:<unit>:<body>/rider``, a root of its own), so
    :func:`plan_unit_datums` seats it on the ground (or pad) under its own
    parts with no wall base — never on its host's walls, and never on the
    per-body low-side foot, which reads a figure's hands inside the contact
    band as feet (SBRJ ``policeman4``: 0.90 m under)."""
    out = []
    for body in freed:
        boxes = [b for i in body for b in shims[i].part_boxes]
        out.append(PlanUnit(
            id=f"fu:{shims[body[0]].key[0]}:{body[0]}/rider",
            bodies=tuple(shims[i].key for i in body),
            pids=frozenset().union(*(shims[i].pids for i in body)),
            members=tuple(sorted({shims[i].resource for i in body})),
            boxes=tuple(boxes), area_m2=union_area_m2(boxes)))
    return out


def _rider_witness(plan: _t.Any, shims: _t.Sequence[_PShim], ml: float,
                   mo: float) -> _t.Callable:
    """owner RULINGS 2026-11-13r (#2053): the free-rider witness at the
    law's ``[basin] contact_band_m`` and ``[placement] split_tol_m``
    (``airport/rider_floor``)."""
    from ..law import Law
    from .contents import _poly
    from .rider_floor import free_rider_witness
    st = Law.load().tables.structures
    return free_rider_witness(
        plan, shims, lambda i: _poly(shims[i].rings, shims[i].part_boxes,
                                     ml, mo), ml, mo,
        float(st.basin.contact_band_m), float(st.placement.split_tol_m))


def _top_y(pids: _t.AbstractSet[int], parts_of: _t.Mapping[int, _t.Any]
           ) -> "float | None":
    """A body's highest authored y over its solid parts (``base_y +
    height_m``) — the reading ``sheet_chain`` refuses a below-grade sheet
    on (issue #1172); ``None`` where no part is known."""
    tops = [float(parts_of[q].base_y)
            + float(getattr(parts_of[q], "height_m", 0.0) or 0.0)
            for q in pids if q in parts_of and not parts_of[q].line]
    return max(tops) if tops else None


def _centres(boxes: _t.Sequence[tuple[float, float, float, float]],
             cap: int) -> list[tuple[float, float]]:
    step = max(1, len(boxes) // cap)
    return [(0.5 * (b[0] + b[2]), 0.5 * (b[1] + b[3])) for b in boxes[::step]]


def plan_unit_datums(units: _t.Sequence[PlanUnit], plan: _t.Any,
                     surface: _ar.Surface, pads: _t.Sequence[_ar.PadRing],
                     cluster_min_m2: float, piece_reach_m: float = 0.0,
                     wall_min_m: float = 0.0, span_max_m: float = 0.0,
                     counts: "dict | None" = None,
                     rims: _t.Sequence[_ar.RimRing] = (),
                     column: _t.Any = None
                     ) -> dict[str, tuple[float, str, str]]:
    """§16g (2)'s PRIORITY DATUM, read PLAN-WIDE: ``unit id -> (zero,
    where, source)``.

    DECK first — the plan itself carries a deck member's own datum
    (``Member.deck_datum_z``, §16e (2)/(6)), so the piers and clutter
    chained to it take the deck's plane without any bridge-specific law,
    which is 13bo's own test.  Then the PAD most of the unit's footprint
    stands on (its OWN plane, ``median(pad.z)`` — the §30 (4) cluster pad
    for a unit over ``cluster_pad_min_m2``).  Then the median ground under
    its part centres.

    ONE PAD DATUM RULE (owner RULINGS 2026-09-17t): the pad's own plane is
    its MEDIAN, over EVERY FACE of the ref, and this function is called
    IDENTICALLY for the cluster seat and for a §16g (6) connector's end
    datum — 14az's ``pad_between_aprons`` low side is retired and the
    ``low_side`` parameter is gone, so the two seats cannot drift apart
    again (17s measured them 0.95 m apart on HECA's ``building9``).

    The ground is sampled at the PART CENTRES rather than at the feet: the
    feet belong to a staged body and this pass runs before any staging.  A
    unit whose every centre falls off the surface takes no datum and its
    bodies keep whatever the per-unit passes give them.

    #2118 (``zero_level_seat``): a unit whose walls all stand a storey under
    its zero takes the RIM of the basin ring it stands in (``rims``), or,
    on PILES (every wall a ``column``, ``free_column.law_of``), its
    zero-level contacts — before the pad and the ground."""
    by_key: dict[tuple[int, int], _t.Any] = {}
    for ui, u in enumerate(plan.units):
        for mi, m in enumerate(u.members):
            by_key[(ui, mi)] = m
    out: dict[str, tuple[float, str, str]] = {}
    parts = {p.pid: p for u in plan.units for m in u.members for p in m.parts}
    #: R5 (#1214 round 3): part id -> its frame's (anchor, authored lift)
    frame_of = {p.pid: (tuple(round(float(q), 9) for q in getattr(u, "anchor", ())),
                        float(getattr(u, "agl_m", 0.0) or 0.0))
                for u in plan.units for m in u.members for p in m.parts}
    #: 19u: unit id -> (highest pavement its pieces imply, its walled files)
    pav: dict[str, tuple[float, frozenset]] = {}
    #: 22b: unit root id -> its walls' median authored base, read once
    frame_base: dict[str, float] = {}
    from ..law import Law
    from .airside_group_seat import storey_m
    storey = storey_m(Law.load())
    pad_read: dict[str, bool] = {}
    adapted = frozenset(getattr(plan, "adapted_frame_pids", ()) or ())
    adapted_memo: dict[str, "float | None"] = {}
    member_of = {p.pid: m for u in plan.units for m in u.members for p in m.parts}
    from .adapted_riders import authored_zeros
    authored = authored_zeros(getattr(plan, "authored_seats", ()) or ())
    # #1884 r2 (A): a footless unit's walls on their AUTHOR'S TERRAIN
    from . import terrain_base as _tb
    terrain = _tb.law_of(surface, plan, wall_min_m, float(
        Law.load().tables.structures.rebake.elevated_base_m))
    terrain_of = (terrain, member_of, counts) if terrain is not None else None
    all_pids = frozenset(q for v in units for q in v.pids)
    #: #2195: pad piece -> (root, its pad's level, root base, own base)
    levels: dict[str, tuple[str, float, float, float]] = {}
    for un in units:
        zero: float | None = None
        where = src = ""
        # #1977: a unit holding a runway-end walled plate rides the plate
        wz = walled_unit_zero({id(member_of[q]): member_of[q] for q in un.pids
                               if q in member_of}.values(), surface)
        if wz is not None:
            out[un.id] = (wz, "", WALLED_SRC)
            continue
        if adapted:
            # #1726: a unit touching a TERRAIN-ADAPTED member of its own
            # frame (never re-seated) takes that member's zero
            az = _adapted_zero(un, units, adapted, frame_of, surface, adapted_memo,
                               authored)
            if az is not None:
                from .adapted_riders import ADAPTED_SRC
                out[un.id] = (az, "", ADAPTED_SRC)
                continue
        zl = _zero_level(un, parts, frame_of, rims, surface, all_pids,
                         member_of, wall_min_m, storey, column)
        if zl is not None:
            out[un.id] = zl
            continue
        # §16g (7): THE DECK IS NO LONGER THE UNIT'S DATUM.  It is lent,
        # per body, to the bodies whose footprint polygons touch it
        # (``PlanUnit.deck_pids``, overlaid by :func:`plan_wide_seats`);
        # what this function computes is the datum for everything ELSE.
        # A plan with no ring field publishes no ``deck_pids`` and the
        # whole unit takes the deck, which is the pre-(7) reading.
        pts = _centres(un.boxes, FAMILY_CONTACTS_MAX)
        if zero is None:
            cc = [(la, lo, 0.0, surface(la, lo)) for la, lo in pts]
            cc = [q for q in cc if q[3] is not None]
            if not cc:
                continue
            p = pad_plurality(cc, pads)
            # owner RULINGS 2026-10-22b (#1214): the WALLS seat the unit —
            # its zero stands where its perimeter walls' feet meet the pad
            # (or the ground), not where its authored y = 0 would
            base = _wall_base(un, units, parts, wall_min_m, frame_base, frame_of,
                              terrain_of)
            if p is not None and p.z and _below_its_pad(cc, p, storey, surface, pad_read):
                # #1599: every centre stands a storey or more UNDER the
                # pad's plane — the unit stands wholly on a LOWER LEVEL of
                # the pad (RULINGS 2026-10-19ai folds the level into its
                # block for a unit that spans both), so it takes the ground
                # it stands on; the pad's datum floated KATL's small
                # building 9.70 m (28p (2): units never float off the pad)
                zero, where, src = _median([q[3] for q in cc]) - base, "", "ground"
            elif p is not None and p.z:
                # §16g (10) (9) (2) AMENDED — ONE PAD DATUM RULE, THE
                # MEDIAN (owner RULINGS 2026-09-17t: "Pad datum: median,
                # one rule for both seats").  14az's LOW SIDE reading is
                # RETIRED.  It was written for a pad pinned between two
                # aprons, where the plane's median floats the low edge by
                # half the fall; measured on the shipped law it took
                # ``min(p.z)`` over the WHOLE ring of ONE face — at LEMD
                # the T4 unit (1,216 x 516 m, 64 bodies) seated on the
                # single lowest vertex of ``building45`` 590 m from the
                # owner's points, 1.0-1.9 m UNDER apron ``pav12``
                # (RULINGS 2026-09-17u).  Two seats on one pad also
                # disagreed by 0.95 m at HECA, because the connector
                # datum below never took the low side (17s).  The MEDIAN,
                # over EVERY face of the ref (fix C, :func:`pad_plurality`
                # folds them), is now the one rule both seats take.
                zero, where, src = _median(list(p.z)) - base, p.ref, "pad"
                if cluster_min_m2 > 0.0 and un.area_m2 >= cluster_min_m2:
                    src = "cluster_pad"
                # #2195: the piece's OWN walls' base, for ``level_base``
                levels[un.id] = (_unit_root(un.id), zero + base, base, _wall_base(
                    un, [un], parts, wall_min_m, {}, frame_of, terrain_of))
            else:
                zero, where, src = _median([q[3] for q in cc]) - base, "", "ground"
            # owner RULINGS 2026-10-19u (#798 (a)): a unit standing on
            # rolled-on pavement is read for ``one_building``, here in the
            # plan, so the unit-carried pieces and the bind read one zero
            from .one_building import pavement_top, walled_files
            mine = [parts[q] for q in sorted(un.pids) if q in parts]
            top = pavement_top(cc, mine, surface)
            if top is not None:
                pav[un.id] = (top, walled_files(mine, plan, wall_min_m))
        out[un.id] = (zero, where, src)
    # #2195: a unit authored on two levels, standing on pads at both
    from .level_base import level_zeros
    for uid, z in level_zeros(levels, storey, counts if counts is not None else {}).items():
        out[uid] = (z, *out[uid][1:])
    from .one_building import one_building_groups
    return one_building_groups(units, out, pav, piece_reach_m, span_max_m)


def _zero_level(un: _t.Any, parts: _t.Mapping[int, _t.Any],
                frame_of: _t.Mapping[int, tuple], rims: _t.Sequence[_t.Any],
                surface: _t.Any, all_pids: _t.AbstractSet[int],
                member_of: _t.Mapping[int, _t.Any], wall_min_m: float,
                storey: float, column: _t.Any) -> "tuple[float, str, str] | None":
    """#2118 (``zero_level_seat.unit_zero``): the unit's datum where its
    walls are not its ground; ``None`` otherwise."""
    from . import zero_level_seat as _zl
    return _zl.unit_zero(un, all_pids, parts, member_of,
                         {q: f[0] for q, f in frame_of.items()}, rims, surface,
                         wall_min_m, storey, AUTHOR_GROUND_M, column)


def _adapted_zero(un: _t.Any, units: _t.Sequence[_t.Any],
                  adapted: _t.AbstractSet[int],
                  frame_of: _t.Mapping[int, tuple], surface: _t.Any,
                  memo: dict, authored: _t.Sequence[tuple] = ()) -> "float | None":
    """#1726 (owner sim read KBWI 2026-11-03; RULINGS 2026-10-22o "connected
    objects stay as one group"): the zero of the TERRAIN-ADAPTED member
    the unit's parts touch in their own frame (``RebakePlan.
    adapted_frame_pids``).  That member keeps its authored row — it is
    never re-seated (09q (1)) — so X-Plane stands its ``y = 0`` on the
    mesh at the frame's origin plus the row's lift; the unit takes that
    zero, with no wall-base lift: the walls of one authored frame already
    stand where its author drew them.  Read over every piece of the unit
    (one root id) so the pieces keep one zero; ``None`` where no part of
    the unit touches one, or the surface reads nothing at the origin.
    ``authored``: ``adapted_riders.authored_zeros`` -- a row written at the
    zero its terrain was adapted for stands there, not on the mesh."""
    root = _unit_root(un.id)
    if root not in memo:
        pids = set()
        for v in units:
            if _unit_root(v.id) == root:
                pids |= set(v.pids)
        touch = sorted(q for q in pids if q in adapted and q in frame_of)
        memo[root] = None
        if touch:
            by: dict[tuple, int] = {}
            for q in touch:
                by[frame_of[q]] = by.get(frame_of[q], 0) + 1
            (anchor, lift), _n = max(sorted(by.items()), key=lambda kv: kv[1])
            from .adapted_riders import frame_zero
            memo[root] = (frame_zero(surface, anchor, lift, authored)
                          if len(anchor) >= 2 else None)
    return memo[root]


def _below_its_pad(cc: _t.Sequence[tuple], pad: _t.Any, storey: float,
                   surface: _t.Any = None, memo: "dict | None" = None) -> bool:
    """#1599: does the surface under EVERY one of ``cc``'s points stand at
    least one storey (``[building_pad] low_level_min_step_m``) under
    ``pad``'s plane (its median)?  Read only where the ``surface`` IS the
    pad's (:func:`_surface_reads_pad`); ``storey`` 0 disarms."""
    if storey <= 0.0 or not cc:
        return False
    plane = _median(list(pad.z))
    if max(float(q[3]) for q in cc) > plane - storey:
        return False
    if surface is None:
        return True
    memo = {} if memo is None else memo
    if pad.ref not in memo:
        memo[pad.ref] = _surface_reads_pad(pad, plane, storey, surface)
    return memo[pad.ref]


def _surface_reads_pad(pad: _t.Any, plane: float, storey: float,
                       surface: _t.Any) -> bool:
    """Does the surface read ``pad``'s ``plane`` over at least one of its
    faces (that face's ring median within a storey of it) — the pad's own
    face, not another ground under the sampler?"""
    for rg in (getattr(pad, "rings", ()) or (pad.ring,)):
        zs = [surface(la, lo) for la, lo in rg]
        zs = [float(z) for z in zs if z is not None]
        if zs and abs(_median(zs) - plane) < storey:
            return True
    return False


def _unit_root(uid: str) -> str:
    """The id of the unit a pad-level or block piece was cut from
    (``fu:16:6938/p2/b1`` -> ``fu:16:6938``)."""
    return str(uid).split("/", 1)[0]


def _wall_base(un: _t.Any, units: _t.Sequence[_t.Any],
               parts: _t.Mapping[int, _t.Any], wall_min_m: float,
               memo: dict,
               frame_of: "_t.Mapping[int, tuple] | None" = None,
               terrain: "tuple | None" = None) -> float:
    """Owner RULINGS 2026-10-22b (#1214): "for any closed object group,
    like a building with solid walls, we only need to check the
    perimeter/wall objects to determine the seat".  The authored ``y`` the
    unit's WALLS stand on, which the datum subtracts so the walls' feet
    meet the pad or the ground.  Read over every piece of the UNIT the
    pad-level and block passes cut (one root id), so the pieces of one
    building still take one zero.

    #1214 round 3, R5: A LIFTED FRAME STANDS ON THE AUTHOR'S GROUND.  The
    unit's DOMINANT frame (one anchor spelling: the frame most of its walls'
    feet belong to) with an authored ``OBJECT_AGL`` lift > 0 has its author's
    ground plane at ``y_g = -lift`` — his correction for the stock terrain
    under that frame — and it is the base, when the LOWEST plane of that
    frame's walls' feet (:data:`PLANE_SHARE` of them or more) lies within
    :data:`AUTHOR_GROUND_M` of it (the cross-check).  The other frames chained
    to it stand on the same ground by their own lift
    (``open_frame_seat.group_zero``).  KMCI's
    terminal (148 members at one anchor, ``OBJECT_AGL +8.499``): its walls
    stand on two floors, y -8.5 and y -1.1, and the median (-1.10) put the
    concourse on the apron and the lower floor 7.4 m under it.

    The lift may be NEGATIVE (the author's ground above the object's
    origin), and a unit with no walled FEET reads its walled parts' BASES
    for the cross-check (#1214 round 6: KMCI's building at y +5.09 under
    ``OBJECT_AGL -5.502`` floated 5 m standing its y = 0 on the ground).

    #1884 round 2 (A): A FOOTLESS UNLIFTED UNIT'S WALLS ON ITS AUTHOR'S
    TERRAIN stand by their base: ``terrain`` = ``(terrain_base.TerrainLaw,
    pid -> Member, counts)``; where no part of the unit has a foot and
    ``terrain_base.unit_base``'s witness holds, the base is the walls'
    lowest plane (LOWS ``fu:1:263``: the hill houses at y +33.6 floated
    31.95 m on y = 0).

    Else the median authored ``y`` of the ground-contact FEET of its walled
    parts (solid height >= ``wall_min_m``); 0.0 (the zero on the pad) where
    the unit names no walled part, or ``wall_min_m`` is 0."""
    if wall_min_m <= 0.0 or not getattr(un, "pids", None):
        return 0.0
    root = _unit_root(un.id)
    if root not in memo:
        pids = set()
        for v in units:
            if _unit_root(v.id) == root:
                pids |= set(v.pids)
        # the walls' FEET — the ground contacts of the walled parts, never a
        # part's base (a tower's cab is walled too, 70 m up)
        ys = sorted(float(f[2]) for q in pids
                    if q in parts and not getattr(parts[q], "line", False)
                    and float(getattr(parts[q], "height_m", 0.0) or 0.0) >= wall_min_m
                    for f in (getattr(parts[q], "feet", ()) or ()))
        memo[root] = ys[len(ys) // 2] if ys else 0.0
        if frame_of:
            # the DOMINANT frame: the one standing on most of the walls' feet
            by: dict[tuple, list[float]] = {}
            for q in pids:
                if (q in parts and q in frame_of and not getattr(parts[q], "line", False)
                        and float(getattr(parts[q], "height_m", 0.0) or 0.0) >= wall_min_m):
                    by.setdefault(frame_of[q], []).extend(
                        float(f[2]) for f in (getattr(parts[q], "feet", ()) or ()))
            by = {k: v for k, v in by.items() if v}
            footless = not by
            if footless:
                # #1214 round 6: a FOOTLESS unit's walls stand on their own
                # bases (KMCI 39.294747, -94.724552: a building authored at
                # y +5.09 under OBJECT_AGL -5.50 floated 5 m on y = 0)
                for q in pids:
                    if (q in parts and q in frame_of and not getattr(parts[q], "line", False)
                            and float(getattr(parts[q], "height_m", 0.0) or 0.0) >= wall_min_m):
                        by.setdefault(frame_of[q], []).append(float(parts[q].base_y))
            if by:
                fr, yd = max(sorted(by.items()), key=lambda kv: len(kv[1]))
                lift = fr[1]
                near = sum(1 for y in yd if abs(y + lift) <= AUTHOR_GROUND_M)
                below = sum(1 for y in yd if y < -lift - AUTHOR_GROUND_M)
                # a NEGATIVE lift is the author's ground as well: y = -lift
                if (lift != 0.0 and near >= PLANE_SHARE * len(yd)
                        and below < PLANE_SHARE * len(yd)):
                    memo[root] = -lift
                elif footless and lift == 0.0 and terrain is not None:
                    tb = _terrain_base(pids, parts, frame_of, fr, wall_min_m, terrain)
                    if tb is not None:
                        memo[root] = tb
    return memo[root]


def _terrain_base(pids: _t.AbstractSet[int], parts: _t.Mapping[int, _t.Any],
                  frame_of: _t.Mapping[int, tuple], fr: tuple, wall_min_m: float,
                  terrain: tuple) -> "float | None":
    """:func:`_wall_base`'s #1884 r2 (A) clause: ``terrain_base.unit_base``
    over the unit's walled parts — only where NO part of the unit has a
    foot (witness (4): nothing of it stands on anything) and every walled
    part is of the one frame ``fr`` (two frames' heights are doubt)."""
    from . import terrain_base as _tb
    law, member_of, counts = terrain
    mine = [parts[q] for q in sorted(pids) if q in parts]
    if any(getattr(p, "feet", ()) for p in mine):
        return None
    walled = [p for p in mine if _tb.is_walled(p, member_of.get(p.pid), wall_min_m)]
    if any(frame_of.get(p.pid) != fr for p in walled):
        return None
    return _tb.unit_base(walled, fr[0], fr[1], law, counts, mine)


#: R5's cross-check: the lowest wall-foot plane lies this close to the
#: author's ground ``-lift`` (22o: "come within a meter")
AUTHOR_GROUND_M = 1.0
#: ...and a PLANE of the walls' feet is at least this share of them (the
#: few feet of a sump or a stair well under the floor are no plane)
PLANE_SHARE = 0.1


def _airside_floor(cc: _t.Sequence[tuple[float, float, float, float]],
                   surface: _ar.Surface) -> "float | None":
    """§16g (2) AMENDED (owner RULINGS 2026-09-17x (1)): THE GRADED
    AIRSIDE SURFACE UNDER THIS BODY'S OWN GROUND-CONTACT FEET — the zero
    its own feet imply, or ``None`` where it has no foot on a rolled-on
    face.

    Owner: the graded airside surface is a FLOOR under every unit member;
    §16g rigidity yields to the apron (airside is king).  A pack terminal
    is one mesh at one datum and cannot bend, but the apron under it is
    lawfully graded and VISIBLE — a buried kiosk or door is a defect the
    pilot reads, a member 1 m higher than its neighbour 600 m away is
    not.  MEASURED (17u): LEMD's T4 unit is 1,216 x 516 m and its one
    plane, carried 600 m, put 64 bodies 1.0-1.9 m under apron ``pav12``.

    THE READING IS §17 (2)'s — THE MEDIAN FOOT, never the whole plan box
    and never one low foot: one foot over lower ground must not float the
    body.  The role test is §17's own (``anchor_rule._all_on_rolled``'s
    two sampler-carried channels, ``surface.roles`` /
    ``surface.rolled_on``, read PER FOOT here because a member with one
    foot off the apron still has an apron under the rest of it).  A
    sampler carrying no roles reads NO FLOOR: no reading is no evidence,
    and the unit's own datum stands."""
    if not cc:
        return None
    roles = getattr(surface, "roles", None)
    rolled = getattr(surface, "rolled_on", None)
    if roles is None or not rolled:
        return None
    step = max(1, len(cc) // FAMILY_CONTACTS_MAX)
    qs = list(cc[::step])
    got = roles.roles_many([q[0] for q in qs], [q[1] for q in qs])
    zs = [q[3] - q[2] for q, r in zip(qs, got) if r in rolled]
    if not zs:
        return None
    return _median(zs)


def _elevated_pids_over(c: _t.Any, st: _t.Any) -> frozenset[int]:
    """§16g (10) (4) AMENDED (owner RULINGS 2026-09-17t): THE PART IDS OF
    THE PLACEMENT'S OWN ELEVATED MEMBERS THAT STAND OVER THIS BODY — the
    parts §15 will merge into this body's file, read at plan time by §15
    (1) (a)'s own relation (PLAN OVERLAP of the part boxes,
    ``placement_boxes.parts_overlap``, never the hull).

    They are the leaf's own walls.  A MATERIAL-SLICED pack (HECA's
    ``Airport/T23/T3_brick_clean.obj``: 138 parts, elevated façade panels
    with no feet plus 0.49 m ground plinths) puts every ground contact
    under ``chain_min_height_m`` and every wall out of the candidate pool
    (``placement_plan`` builds candidates from footed non-elevated groups,
    ``attach_elevated=False``), so the plinth's OWN pids name no unit and
    it fell to its own sloping apron — the shell written in pieces 2.34 m
    apart (RULINGS 2026-09-17s).  Its walls are in the unit; this is how
    the seat finds them.  The CHAIN is not touched: these pids are read
    for the SEAT lookup only, never offered to ``_clusters``."""
    el = getattr(st, "elevated", None) if st is not None else None
    if not el:
        return frozenset()
    mine = list(c.part_boxes) or ([c.box] if c.box else [])
    if not mine:
        return frozenset()
    raw = getattr(st, "raw", ())
    pbx = getattr(st, "part_boxes", ())
    out: set[int] = set()
    for i in sorted(el):
        if i >= len(raw) or i >= len(pbx):
            continue
        if _pb.parts_overlap(pbx[i], mine) > 0.0:
            out.update(p.pid for p in raw[i][0])
    return frozenset(out)


def _bind_plan_wide(cands: list, by_mi: _t.Mapping[int, _t.Any],
                    surface: _ar.Surface, counts: dict,
                    plan_wide: _t.Mapping[int, tuple],
                    *, visual_m: float, connector_span_m: float,
                    touch_m: float = 0.0,
                    cluster_of: "_t.Mapping[int, int] | None" = None,
                    airside_floor: bool = False,
                    pads: _t.Sequence[_ar.PadRing] = (),
                    welded: "_t.Mapping[int, _t.Iterable[int]] | None" = None
                    ) -> list[Family]:
    """§16g (1)/(2) PLAN-WIDE (owner RULINGS 2026-09-13bw): seat every
    candidate of this pass at the datum ITS PLAN-WIDE UNIT was given.

    ``plan_wide`` maps a PART ID to ``(unit id, zero, where, source,
    connector ends, the HIGH end's own seat)`` — the join is the pid,
    because the plan's body keys and a staged candidate's ground groups
    are different partitions of the same triangles and the part is what
    both are made of.  A candidate whose pids name no unit (a body
    touching nothing) is left alone: it seats by §16c as it always did —
    UNLESS §16g (10) (4) as amended by 17t finds the unit through the
    body's own ELEVATED members (:func:`_elevated_pids_over`), which is
    the only way a material-sliced pack's plinths can reach the walls
    standing on them.

    §16g (6) (owner RULINGS 2026-09-13cn): an identified CONNECTOR is NOT
    dropped out of the bind.  It is moved onto the seat of the unit its
    HIGH end touches, with both ends recorded in ``connector_of``; when
    §10's station cut is written for it, each piece keeps its own end's
    datum and grades between.  It never reaches §16c's low-side foot,
    which is what put SPJC's viaduct 7.81 m above the terminal (13cn).

    THE HIGH-END SEAT IS TAKEN ONLY BY A BODY THAT PASSES ALL THREE
    TESTS.  The plan names the TOPOLOGY (span + two ends); the GROUND STEP
    is a staged reading and lives here, so a long body whose ends stand at
    the same height is an ordinary MEMBER of its whole unit and keeps the
    unit's datum — moving it onto one end's component would be the same
    expulsion under a new name."""
    from .pad_block_seat import seat_unit as _seat_unit
    counts.setdefault("unit_connectors_cut", 0)
    counts.setdefault("unit_connectors_seated", 0)
    counts.setdefault("unit_leaf_seated_by_elevated", 0)
    per_uid: dict[str, dict[int, list]] = {}
    info: dict[str, tuple[float, str, str]] = {}
    conn: dict[int, tuple[str, str]] = {}
    left: dict[str, dict[int, list]] = {}
    far: list[tuple[int, _t.Any, str, list]] = []
    wet: set[int] = set()
    for ci, c in enumerate(cands):
        if c.body_class in (_ar.LINE_SEGMENT, _ar.BASIN):
            continue
        hit: dict[str, int] = {}
        for q in c.pids:
            got = plan_wide.get(q)
            if got is not None:
                hit[got[0]] = hit.get(got[0], 0) + 1
        st = by_mi.get(c.member)
        pids = frozenset(c.pids)
        if not hit:
            # §16g (10) (4) AMENDED (owner RULINGS 2026-09-17t, fix A on
            # the scout's attribution 17s): A LEAF IS STILL NEVER A LINK,
            # BUT A LEAF SEATS IN THE UNIT ITS OWN ELEVATED MEMBERS
            # BELONG TO.  The join stays the pid — only the pid SET grows,
            # by the parts §15 will merge into this body's file.  Read
            # ONLY where the body's own pids name no unit at all, so no
            # body that already had a seat can be moved by it.
            ep = _elevated_pids_over(c, st)
            for q in ep:
                got = plan_wide.get(q)
                if got is not None:
                    hit[got[0]] = hit.get(got[0], 0) + 1
            if hit:
                pids = pids | ep
                counts["unit_leaf_seated_by_elevated"] = \
                    counts.get("unit_leaf_seated_by_elevated", 0) + 1
        if not hit:
            continue
        # issue #126: a candidate on two BLOCKS of one cut unit is seated
        # where its WELDED parts stand (``pad_block_seat.seat_unit``, the
        # same call ``placement_plan._split_by_unit`` made for its group)
        _gs = getattr(st, "groups", None) or ()
        _feet = (tuple(f for i in _gs[c.group] for f in st.raw[i][3])
                 if 0 <= c.group < len(_gs) else ())
        uid = _seat_unit(pids, plan_wide, welded, _feet, pads, None,
                         c.resource) or max(sorted(hit), key=lambda k: hit[k])
        row = plan_wide[next(q for q in sorted(pids)
                             if plan_wide.get(q, ("",))[0] == uid)]
        z, where, src = row[1], row[2], row[3]
        if st is None:
            continue
        cc = _contacts_of(c, st, surface)
        if not cc:
            continue
        pair = row[4] if len(row) > 4 else ("", "")
        high = row[5] if len(row) > 5 else None
        # unit-platform spec §2: the plan's ONE verdict decides where it
        # was stamped ("cut" -> the low end's seat); only a plan written
        # before the stamp re-asks the staged ground-step test
        verdict = row[6] if len(row) > 6 else ""
        if (high is not None and pair and pair[0] != pair[1]
                and (verdict == "cut"
                     or (not verdict
                         and _is_connector(c, cc, connector_span_m, visual_m,
                                           ends=pair)))):
            conn[ci] = pair
            uid, z, where, src = high
            counts["unit_connectors_seated"] = \
                counts.get("unit_connectors_seated", 0) + 1
        elif src != "ground" and _far_below(cc, z, visual_m):
            # owner RULINGS 2026-10-19aq (#721): A BODY WHOSE OWN GROUND
            # IS FAR BELOW ITS UNIT'S DATUM LEAVES THE UNIT and keeps the
            # seat §16c gave it on its own ground.  A body the §16c (7)
            # bind put on a senior still follows that senior
            # (``placement_atom.follow_seniors``), so a rigid cluster never
            # splits here: only a senior or an unbound body leaves.  The
            # verdict waits for the unit's other contacts (#1140,
            # :func:`_rests_on_unit`).
            far.append((ci, st, uid, cc))
        elif _ar.hangs_over_water(cc, surface, z, visual_m, _ar.box_points(
                c.part_boxes or ((c.box,) if c.box else ()))):
            # #1896: A MEMBER THE UNIT'S ZERO WOULD HANG OVER WATER is far
            # from it whatever the datum's source — water is no ground
            # (R12 amendment 1); the same rest test keeps a deck on the
            # unit's own piers (PAKT's float-dock piles stood 6.1 m over
            # the water on the shore unit's median ground)
            far.append((ci, st, uid, cc))
            wet.add(ci)
        per_uid.setdefault(uid, {})[ci] = cc
        info[uid] = (z, where, src)
    resting: set[int] = set()
    grew = True
    while grew:          # a deck on a deck that rests on the unit rests on it
        grew = False
        for ci, _st, uid, cc in far:
            if ci not in resting and _rests_on_unit(
                    cands[ci], cc, _others(cands, per_uid[uid], ci, resting),
                    info[uid][0], touch_m, visual_m):
                resting.add(ci)
                grew = True
    for ci, st, uid, cc in far:
        if ci in resting:
            counts["unit_members_kept_resting_on_unit"] = \
                counts.get("unit_members_kept_resting_on_unit", 0) + 1
            continue
        why = ("unit_members_left_over_water" if ci in wet
               else "unit_members_left_far_below")
        counts[why] = counts.get(why, 0) + 1
        _leave(cands, ci, st, uid)
        del per_uid[uid][ci]
        left.setdefault(uid, {})[ci] = cc
    for uid in [k for k, per in per_uid.items() if not per]:
        del per_uid[uid]
    out: list[Family] = []
    for uid, per in sorted(per_uid.items()):
        zero, where, src = info[uid]
        # A plan-wide unit always holds two bodies or more (a singleton is
        # never a PlanUnit), so ONE candidate of it in this pass is still
        # a member of a unit whose other bodies stand in other passes and
        # takes the unit's datum (13bw: one zero across plan units by
        # construction).  S6 (#30/#10): a host's CONTENTS authored in
        # another placement row were exactly this case and kept their own
        # ground.  Only the per-unit path (no plan-wide map) keeps the
        # "a family of one is no family" guard.
        if len(per) < 2 and not any(ci in conn for ci in per):
            counts["unit_lone_in_pass_seated"] = \
                counts.get("unit_lone_in_pass_seated", 0) + 1
        # §16g (2): PAVEMENT IS KING only for a unit standing ENTIRELY on
        # rolled-on pavement.  Read over the candidates THIS pass holds —
        # a plan-wide unit split across passes is judged per pass, which
        # is the one place the plan-wide reading cannot reach.
        if src == "one_building":
            # owner RULINGS 2026-10-19u (#798 (a)): a multi-file building on
            # rolled-on pavement seats WHOLE on the one datum the plan gave
            # it (:func:`plan_unit_datums`) — never per piece on the
            # pavement under its own feet, and never raised per rigid
            # cluster (17x's floor is already in that datum)
            counts["unit_one_building"] = counts.get("unit_one_building", 0) + 1
            out.extend(_seat(cands, by_mi, surface, counts, per, float(zero),
                             where, src, uid, visual_m,
                             conn={ci: conn[ci] for ci in per if ci in conn}))
            continue
        if all(_all_on_pavement(cc, surface) for cc in per.values()):
            counts["unit_all_on_pavement"] = \
                counts.get("unit_all_on_pavement", 0) + 1
            continue
        # §16g (2) AMENDED (owner RULINGS 2026-09-17x (1)): THE GRADED
        # AIRSIDE SURFACE IS A FLOOR UNDER EVERY MEMBER.  Read per
        # member at its own feet (:func:`_airside_floor`), then RAISED
        # to the whole RIGID CLUSTER's highest floor, so a body welded
        # to another at 2 mm can never be written as a step: the pieces
        # move together or not at all.  A member with no airside foot
        # keeps the unit datum; a floor at or below the datum changes
        # nothing.
        floors = (_cluster_floors(per, surface, cluster_of, zero, counts)
                  if airside_floor else {})
        out.extend(_seat(cands, by_mi, surface, counts, per, zero, where,
                         src, uid, visual_m,
                         conn={ci: conn[ci] for ci in per if ci in conn},
                         floors=floors))
    for uid, per in sorted(left.items()):
        out.extend(_left_units(cands, by_mi, surface, counts, per, uid,
                               touch_m, visual_m))
    return out


def _left_units(cands: list, by_mi: _t.Mapping[int, _t.Any],
                surface: _ar.Surface, counts: dict,
                per: _t.Mapping[int, list], uid: str, touch_m: float,
                visual_m: float) -> list[Family]:
    """owner RULINGS 2026-10-19aq (#721): the bodies of ONE MEMBER that
    LEFT unit ``uid`` and still touch each other stand on their OWN ground
    TOGETHER — §16g (1)'s chaining read over that member's leavers alone,
    each chain one zero at the median ground under its contacts (§16g
    (2)'s last datum), so one building's wings never step apart where the
    unit let them go.  Read per member: chained across members the leavers
    of a whole terminal fall into one group whose median is the pad edge's
    (MEASURED, HECA replay: T3_14 then stood 5.8 m over its ground).  A
    lone leaver keeps the seat §16c gave it."""
    if touch_m <= 0.0:
        return []
    by_m: dict[int, list[int]] = {}
    for ci in sorted(per):
        by_m.setdefault(cands[ci].member, []).append(ci)
    groups: list[list[int]] = []
    for _m, ids in sorted(by_m.items()):
        if len(ids) < 2:
            continue
        cls, _adj = _clusters([cands[ci] for ci in ids], touch_m,
                              min_members=1)
        groups.extend([ids[j] for j in cl] for cl in cls if len(cl) >= 2)
    out: list[Family] = []
    for k, grp in enumerate(groups):
        sub = {ci: per[ci] for ci in grp}
        zero = _median([q[3] - q[2] for cc in sub.values() for q in cc])
        got = _seat(cands, by_mi, surface, counts, sub, zero, "", "ground",
                    f"{uid}/left{k}", visual_m)
        for ci in sub:
            _leave(cands, ci, by_mi[cands[ci].member], uid)
        out.extend(got)
    return out


def _own_zero(cc: _t.Sequence[tuple]) -> float:
    """The zero a body's own contacts ask for: the median of ``ground z -
    authored y`` over (at most ``GROUND_OFF_FEET_MAX``-strided) contacts —
    the reading :func:`_seat` reports a member's off-plane residual by."""
    st = max(1, len(cc) // _pb.GROUND_OFF_FEET_MAX)
    return _median([q[3] - q[2] for q in cc[::st]])


def _far_below(cc: _t.Sequence[tuple], zero: float, visual_m: float) -> bool:
    """owner RULINGS 2026-10-19aq (#721): is this body's own ground FAR
    below its unit's datum ``zero``?  Asked only of a STRUCTURE datum (a
    pad, a cluster pad, a deck): a unit on its median ground has no level
    of its own for a member to stand off — its spread is the terrain's.
    "Far" is the cockpit's visual bar (``[cockpit] visual_m``, §31 (1): a
    float over it is a defect the pilot sees) — the same number
    :func:`_seat` reports a member off the plane by; no threshold of its
    own.  ``visual_m`` 0 disarms."""
    return visual_m > 0.0 and bool(cc) and zero - _own_zero(cc) > visual_m


def _rests_on_unit(c: _t.Any, cc: _t.Sequence[tuple],
                   others: _t.Iterable[tuple[_t.Any, _t.Sequence[tuple], bool]],
                   zero: float, touch_m: float, visual_m: float) -> bool:
    """#1140: does this body REST ON ITS UNIT rather than on the ground? Its
    lowest vertices are no ground contact where another body of its unit
    stands UNDER it -- that body's feet inside this one's part boxes, or
    this one's feet inside that body's part boxes (each closed by
    ``touch_m``) -- authored more than ``visual_m`` lower, AND that lower
    body's feet stand on their ground at the unit's datum ``zero`` (median
    ``|ground - (zero + y)|`` within ``visual_m``) or itself rests on the
    unit (``rests``: a deck on a deck, read to a fixed point by the
    caller). Then the unit's own floor there IS on the ground and this
    body is a deck of the structure standing on it: its "own ground" is
    not far below the datum -- it has none -- so it never leaves the unit
    (2026-10-19aq reads a body that stands ON the ground). A unit seated
    above the ground under it (#721, HECA ``T3_14``: its foundation 1.6 m
    under the leaver, on ground 8 m under the datum) witnesses nothing and
    its body still leaves. MEASURED KATL ``terminal_F``: five garage and
    roadway decks (feet y -0.89 ... -10.21 over the unit's floor at
    -13.03, on its lower level) left the cluster-pad unit and were seated
    by their own feet, 1.55-10.87 m under the terminal. The candidates of
    one bind are one anchor family (one authored frame), so their authored
    heights compare."""
    if not cc or visual_m <= 0.0:
        return False
    mine = tuple(c.part_boxes or ((c.box,) if c.box else ()))
    if not mine:
        return False
    y_min = min(q[2] for q in cc)
    ky, kx = m_per_deg_exact(0.5 * (mine[0][0] + mine[0][2]))
    dla, dlo = touch_m / ky, touch_m / kx

    def inside(q, boxes) -> bool:
        return any(b[0] - dla <= q[0] <= b[2] + dla
                   and b[1] - dlo <= q[1] <= b[3] + dlo for b in boxes)

    for o, occ, rests in others:
        low = [q for q in occ if q[2] < y_min - visual_m]
        if not low or (not rests and _median([abs(q[3] - zero - q[2])
                                              for q in low]) > visual_m):
            continue
        theirs = tuple(o.part_boxes or ((o.box,) if o.box else ()))
        if (any(inside(q, mine) for q in low)
                or any(inside(q, theirs) for q in cc)):
            return True
    return False


def _others(cands: _t.Sequence[_t.Any], per: _t.Mapping[int, _t.Sequence[tuple]],
            ci: int, resting: _t.AbstractSet[int] = frozenset()
            ) -> list[tuple[_t.Any, _t.Sequence[tuple], bool]]:
    """``(candidate, its contacts, does it already rest on the unit)`` of
    the unit's candidates in ``per`` but ``ci``."""
    return [(cands[cj], occ, cj in resting) for cj, occ in per.items() if cj != ci]


def _leave(cands: list, ci: int, st: _t.Any, uid: str) -> None:
    """Mark candidate ``ci`` as having LEFT unit ``uid`` (2026-10-19aq): its
    seat is the one §16c gave it; only the anchor learns the unit it left,
    so the pieces it carries ride it (``footprint_carry.contents_seat``)."""
    c = cands[ci]
    a = _dc.replace(c.anchor, left_unit=uid)
    grp0 = (st.groups[c.group] if 0 <= c.group < len(st.groups) else ())
    if grp0:
        from . import placement_carrier as _pc
        k0 = _pc.senior_of(st.raw, grp0)
        r0 = st.raw[k0]
        if r0[2] is c.anchor:
            st.raw[k0] = (r0[0], r0[1], a) + tuple(r0[3:])
    cands[ci] = _dc.replace(c, anchor=a)


def _cluster_floors(per: _t.Mapping[int, list], surface: _ar.Surface,
                    cluster_of: "_t.Mapping[int, int] | None",
                    zero: float, counts: dict) -> dict[int, float]:
    """``candidate -> the floor its seat must not go below`` (§16g (2) as
    amended by 17x), already raised to its RIGID CLUSTER's highest.

    The cluster is §16c (7)'s own, published by ``placement_atom.
    bind_unit`` (``cluster_out``) — never re-derived here.  A candidate
    the bind put in no cluster is its own cluster of one.  Only floors
    ABOVE the unit datum are returned; nothing else can move a seat."""
    own: dict[int, float] = {}
    for ci, cc in per.items():
        f = _airside_floor(cc, surface)
        if f is not None:
            own[ci] = f
    if not own:
        return {}
    by_cl: dict[int, float] = {}
    for ci, f in own.items():
        k = (cluster_of or {}).get(ci, ci)
        by_cl[k] = max(by_cl.get(k, f), f)
    out = {}
    for ci in per:
        k = (cluster_of or {}).get(ci, ci)
        f = by_cl.get(k)
        if f is not None and f > zero:
            out[ci] = f
    if out:
        counts["unit_members_floored"] = \
            counts.get("unit_members_floored", 0) + len(out)
        counts["unit_floor_worst_lift_m"] = max(
            counts.get("unit_floor_worst_lift_m", 0.0),
            round(max(out.values()) - zero, 3))
    return out


def _seat(cands: list, by_mi: _t.Mapping[int, _t.Any], surface: _ar.Surface,
          counts: dict, per: _t.Mapping[int, list], zero: float, where: str,
          src: str, uid: str, visual_m: float,
          conn: "_t.Mapping[int, tuple[str, str]] | None" = None,
          floors: "_t.Mapping[int, float] | None" = None
          ) -> list[Family]:
    """Put every candidate of ``per`` on ``zero`` — the one anchor rewrite
    §16f (2) and §16g (2) both take, factored so the per-unit and the
    plan-wide readings cannot drift apart.

    ``floors`` (§16g (2) as amended by owner RULINGS 2026-09-17x) raises
    a member's seat to the graded AIRSIDE surface under its own feet
    where that stands ABOVE the unit's datum — per RIGID CLUSTER, so
    welded pieces move together.  Empty in the per-unit path and wherever
    the sampler carries no face roles."""
    from . import placement_carrier as _pc
    fid = f"{uid}@{src}"
    mems = sorted({cands[ci].member for ci in per})
    gz = [cands[ci].anchor.surface_z - cands[ci].anchor.y_zero
          for ci in per if cands[ci].anchor.surface_z is not None]
    moved = n_off = n_contacts = 0
    for ci, cc in sorted(per.items()):
        c = cands[ci]
        st = by_mi[c.member]
        n_contacts += len(cc)
        # §16g (2) AMENDED (17x): this member's own seat — the unit's
        # datum, RAISED to the graded airside floor under its rigid
        # cluster where that stands higher.  Everything below reads
        # ``z_i``, so the anchor, the off-plane report and the residual
        # in the reason are all one number.
        z_i = max(zero, float(floors[ci])) if (floors and ci in floors) else zero
        if visual_m > 0.0 and abs(_own_zero(cc) - z_i) > visual_m:
            n_off += 1
        best = min(cc, key=lambda q: (round(abs(q[3] - q[2] - z_i), 6),
                                      round(abs(q[2]), 6), q[0], q[1]))
        own = best[3] - best[2]
        pair = (conn or {}).get(ci)
        a = _ar.Anchor(
            c.anchor.body_class, best[0], best[1], best[3] - z_i,
            f"{UNIT_REASON} {fid} of {len(mems)} member(s) on "
            + (f"pad {where}" if src in ("pad", "cluster_pad")
               else (f"deck {where}" if src == "deck"
                     else (f"its viaduct {where} (RULINGS 2026-10-03e)"
                           if src == VIADUCT_SRC
                           else ("its walled plate's datum (RULINGS 2026-10-27u, #1977)"
                                 if src == WALLED_SRC else "its median ground"))))
            + f" at {zero:.2f} (own ground {own - z_i:+.2f} m)"
            + ("" if z_i <= zero else
               f" — §16g (2)/17x AIRSIDE FLOOR: raised to {z_i:.2f} "
               f"(+{z_i - zero:.2f} m) with its rigid cluster")
            + ("" if pair is None else
               f" — §16g (6)/(7) CONNECTOR between "
               f"{pair[0] or 'open ground'} and {pair[1] or 'open ground'}, "
               + ("seated ONCE with its other legs at the contact where "
                  "they join (RULINGS 2026-09-29v (2))" if "~joint" in fid
                  else "seated on its LOW end's contact (no station cut "
                  "written)")),
            best[3], family=fid,
            connector_of=("" if pair is None else f"{pair[0]}|{pair[1]}"),
            # §16g (2): a unit seat is NOT a mis-anchored body
            unit_seat=True)
        grp0 = (st.groups[c.group] if 0 <= c.group < len(st.groups) else ())
        if not grp0:
            continue
        k0 = _pc.senior_of(st.raw, grp0)
        r0 = st.raw[k0]
        st.raw[k0] = (r0[0], r0[1], a) + tuple(r0[3:])
        _off = _pb.anchor_ground_off(
            a, tuple(f for j in grp0 for f in st.raw[j][3]), surface)
        if c.group < len(st.ground_off):
            st.ground_off[c.group] = _off
        cands[ci] = _dc.replace(c, anchor=a, ground_off=_off)
        moved += 1
    if not moved:
        return []
    counts["bodies_bound_to_unit"] = \
        counts.get("bodies_bound_to_unit", 0) + moved
    counts["footprint_units"] = counts.get("footprint_units", 0) + 1
    counts[f"unit_datum_{src}"] = counts.get(f"unit_datum_{src}", 0) + 1
    if n_off:
        counts["unit_members_off_the_plane"] = \
            counts.get("unit_members_off_the_plane", 0) + n_off
    return [Family(
        id=fid, unit=uid,
        members=tuple(by_mi[m].m.resource for m in mems if m in by_mi),
        bodies=moved, contacts=n_contacts, zero_z=zero, pad=where,
        spread_before_m=((max(gz) - min(gz)) if gz else 0.0),
        spread_after_m=0.0, apart=())]


# ── §16g (5) PER-PLACEMENT ELEVATION (owner RULINGS 2026-09-13bw) ────────

def msl_seats_for_dump(dump: _t.Any, plan: _t.Any,
                       unit_seats: _t.Sequence[tuple[float, float, float,
                                                     float, float, str]],
                       surface: _ar.Surface, pack_root: str,
                       split_idx: _t.AbstractSet[int], *,
                       tol_m: float = 0.02,
                       authored_ground: "float | None" = None,
                       counts: "dict[str, int] | None" = None,
                       hung: "_t.Callable[[int], bool] | None" = None) -> tuple:
    """§16g (5): the placements to seat by their DSF ROW —
    ``OBJECT_MSL lat lon heading elevation``.

    THE POPULATION is the MULTI-ANCHOR resources the plan DROPPED: a
    pack-authored resource placed at two or more rows that the rebake plan
    holds no member for.  One file cannot carry a per-placement offset, so
    the plan drops it and it keeps whatever the terrain does — which is
    the owner's item 1 at KCLT (13bj): "passengers and seat objects ...
    sitting on the ground under the building instead of on the floor".
    The offset therefore goes on the ROW, which is exactly the owner's own
    2026-09-11a/b instruction.

    THE FAMILY RELATION IS THE INVARIANT (owner RULINGS 2026-09-13cb,
    correcting 13by), AS AMENDED BY 2026-09-14bo: A ROW IS SEATED AT ITS
    OWN FEET UNLESS IT STANDS ON THE UNIT'S PAD.

    13cb seated every placement of a unit at the unit's DATUM plus its
    authored offset, wherever its anchor fell.  Measured at LEMD (1.0.336,
    scout ``v2lemd336o``) that put 1,462 of 1,481 rows at exactly three
    elevations — the datums of three airport-wide units — including the
    owner's item 3: seven vehicles on apron 1 m ABOVE the 602.42 plane,
    sunk 0.75–1.14 m into it.  The family relation reaches a placement
    through THE PAD IT SHARES, not through the unit's bounding box: a
    vehicle, loader, marker or sign on open apron 44 m from the pad is on
    the apron.

    So the base is:
      * THE UNIT'S DATUM where the placement STANDS ON IT — the design
        surface at its own feet already equals the datum within ``tol_m``
        (the cluster pad under the terminal: second-floor passengers keep
        their floor), or the unit's datum is a DECK, which the graded
        sheet does not carry at all (13cb's road-under-the-deck case);
      * otherwise THE DESIGN SURFACE AT ITS OWN FEET.
    Plus the authored offset in both cases.  A HUNG row (``hung``, a
    row-index predicate from ``hung_rows.hung_rows``: its geometry stands wholly above
    its origin — a door or a jetway head on the wall) takes the unit's datum
    wherever it stands in the box (#1726).

    WHERE NO GRADED FACE COVERS THE PLACEMENT the row is left alone and
    stays plain ``OBJECT`` / ``OBJECT_AGL``: the DEM governs there, X-Plane
    drapes, and an elevation written from a surface nobody emitted would
    be a guess.  A row whose base IS the surface at its own feet and whose
    authored offset is 0 is likewise left alone — the drape puts it in
    exactly that place and a written row would only freeze it.

    THE AUTHORED OFFSET: an ``OBJECT_AGL`` row's elevation column IS the
    offset; an ``OBJECT_MSL`` row's is an ABSOLUTE against the ground the
    pack was authored on, so the offset is that absolute minus the pack's
    authored ground (never kept as an absolute — the 11b conversion); a
    plain ``OBJECT`` row's offset is 0.  ``authored_ground`` is the
    caller's reading of the datum the pack was built on (the plan's flat
    datum ``z0_m`` where it has one); where none is known an
    ``OBJECT_MSL`` row's offset cannot be recovered and the row is left
    alone rather than guessed at, which the census counts.

    A placement whose row the SPLIT already replaces is never here — the
    two edits would collide, and ``dsf_write.edit_dump`` refuses it."""
    from ..model.placement import MslSeat
    from . import obj8 as _obj8
    c = counts if counts is not None else {}
    have = {m.resource for u in getattr(plan, "units", ()) for m in u.members}
    rows = list(getattr(dump, "placements", ()) or ())
    if not rows:
        return ()
    n_of: dict[str, int] = {}
    for p in rows:
        n_of[p.def_path] = n_of.get(p.def_path, 0) + 1
    # the smallest unit box containing the point wins: a concourse inside
    # a terminal is the seat a body standing in it takes
    boxes = sorted(unit_seats, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
    out: list[MslSeat] = []
    for i, p in enumerate(rows):
        if i in split_idx or n_of.get(p.def_path, 0) < 2:
            continue
        if p.def_path in have or _obj8.is_stock_library_resource(p.def_path):
            continue
        seat = None
        for la0, lo0, la1, lo1, zero, src in boxes:
            if la0 <= p.lat <= la1 and lo0 <= p.lon <= lo1:
                seat = (zero, src)
                break
        if seat is None:
            continue                      # in no unit: §16c seats it
        zero, src = seat
        off = authored_offset(p, authored_ground)
        if off is None:
            c["msl_offset_unrecoverable"] = c.get("msl_offset_unrecoverable", 0) + 1
            continue                      # an MSL row with no known ground
        z = surface(p.lat, p.lon)
        if z is None:
            # §16g (5) as amended (14bo): no graded face at its feet —
            # the row stays plain OBJECT / AGL and X-Plane drapes it
            c["msl_off_sheet_left_draped"] = c.get("msl_off_sheet_left_draped", 0) + 1
            continue
        z = float(z)
        if src == "deck":
            base, why = zero, src        # a deck is not on the graded sheet
            c["msl_base_deck"] = c.get("msl_base_deck", 0) + 1
        elif abs(z - zero) <= tol_m:
            base, why = zero, src        # it STANDS ON the unit's pad
            c["msl_base_unit_pad"] = c.get("msl_base_unit_pad", 0) + 1
        elif hung is not None and hung(i):
            base, why = zero, "hung"     # #1726: it hangs on the unit
            c["msl_base_hung"] = c.get("msl_base_hung", 0) + 1
        else:
            base, why = z, "own_feet"    # §16g (5) amended: its own feet
            c["msl_base_own_feet"] = c.get("msl_base_own_feet", 0) + 1
        if why == "own_feet" and off == 0.0:
            # the drape lands it exactly here; a written row freezes it
            c["msl_left_to_the_drape"] = c.get("msl_left_to_the_drape", 0) + 1
            c["msl_base_own_feet"] -= 1
            continue
        if base == zero and off == 0.0 and abs(z - zero) <= tol_m:
            continue                      # the terrain IS the datum: leave it
        out.append(MslSeat(i, p.def_path, float(p.lon), float(p.lat),
                           float(p.heading_deg), base + off, why))
    return tuple(out)


def authored_offset(p: _t.Any, authored_ground: "float | None"
                    ) -> "float | None":
    """§16g (5) (owner RULINGS 2026-09-13cb): the height THIS placement's
    row asks for above the ground it stands on.

    ``OBJECT_AGL``'s elevation column already is it.  ``OBJECT_MSL``'s is
    an absolute against the ground the pack was AUTHORED on, so the
    offset is that absolute minus ``authored_ground``; with no authored
    ground known the offset cannot be recovered and the caller is told so
    (``None``) rather than handed a guess.  A plain ``OBJECT`` row asks
    for 0 — whatever height its geometry carries is inside the file and
    rides with it."""
    kind = getattr(p, "kind", "OBJECT")
    if kind == "OBJECT_AGL":
        return float(getattr(p, "elevation", 0.0) or 0.0)
    if kind == "OBJECT_MSL":
        if authored_ground is None:
            return None
        return float(getattr(p, "elevation", 0.0) or 0.0) - float(authored_ground)
    return 0.0


def multi_anchor_census(dump: _t.Any, plan: _t.Any,
                        msl: _t.Sequence[_t.Any],
                        split_idx: _t.AbstractSet[int],
                        unit_seats: _t.Sequence[tuple] = ()) -> dict[str, int]:
    """§16g (5) as amended (owner RULINGS 2026-09-13by): how the
    MULTI-ANCHOR placements the plan holds no member for are seated.

    ``multi_anchor_on_ground`` — left alone, the design surface seats
    them (the default and the better one: under a terminal cluster the
    mesh terrain IS the cluster pad, i.e. the floor).
    ``multi_anchor_object_msl`` — written with an elevation because their
    unit's datum is a DECK and on-ground would put them on the road under
    it.  ``multi_anchor_converted_from_msl`` — rows the pack authored as
    ``OBJECT_MSL`` / ``OBJECT_AGL`` for pieces standing on the ground,
    which the conversions pass turns into on-ground rows (the other half
    of the owner's 11b: "remove all hard-coded elevations").

    NONE of them is DROPPED any more, which is the number the ruling
    asks for: KCLT's 205 were dropped only because the plan wanted to
    write one offset into one shared file and could not."""
    from . import obj8 as _obj8
    have = {m.resource for u in getattr(plan, "units", ()) for m in u.members}
    rows = list(getattr(dump, "placements", ()) or ())
    n_of: dict[str, int] = {}
    for p in rows:
        n_of[p.def_path] = n_of.get(p.def_path, 0) + 1
    seated = {m.index for m in msl}
    out = {"multi_anchor_rows": 0, "multi_anchor_in_a_unit": 0,
           "multi_anchor_on_ground": 0, "multi_anchor_object_msl": 0,
           "multi_anchor_converted_from_msl": 0, "multi_anchor_dropped": 0}
    for i, p in enumerate(rows):
        if i in split_idx or n_of.get(p.def_path, 0) < 2:
            continue
        if p.def_path in have or _obj8.is_stock_library_resource(p.def_path):
            continue
        out["multi_anchor_rows"] += 1
        if i in seated:
            out["multi_anchor_object_msl"] += 1
        elif p.kind in ("OBJECT_MSL", "OBJECT_AGL"):
            out["multi_anchor_converted_from_msl"] += 1
        else:
            out["multi_anchor_on_ground"] += 1
        if any(la0 <= p.lat <= la1 and lo0 <= p.lon <= lo1
               for la0, lo0, la1, lo1, _z, _s in unit_seats):
            out["multi_anchor_in_a_unit"] += 1
    return out


# §16g (1)/(2) THE PLAN-WIDE SEATS live in ``footprint_seats`` (issue #104:
# this file passed the 1,500-line split point, RULINGS 2026-09-13bz);
# re-exported here, the name every caller and test reads.  Imported LAST:
# ``footprint_seats`` reads this module's units and datums back.
from .footprint_seats import _end_probe, plan_wide_seats  # noqa: E402,F401
