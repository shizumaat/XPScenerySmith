"""§30 (4) THE CLUSTER PAD — the planar-time half of §16f (7) (owner
RULINGS 2026-09-13bj item 1).

Owner, on KCLT 1.0.327: *"Terminal object families still settling at
different elevations resulting in passengers and seat objects ... sitting
on the ground under the building instead of on the floor inside the
building.  Roof elevations sank in some places as well.  These large
complex structures have to be seated as a unit.  As long as it remains
feasible with grade laws and taxiways, etc. it's acceptable to flatten
large apron areas around big terminals if needed to accommodate a large
terminal cluster."*

That is two laws in one sentence and they live on two sides of the
pipeline.  The OBJECT stage's is §16f (7): one unit, one plane, every
member — walls, roofs, floors, the interior furniture, the pieces
standing on the apron.  The DESIGN surface's is §30 (4): the plane the
object stage seats on must EXIST, which means ONE pad over the cluster's
footprint union (the apron reach that once targeted it is deleted; the
apron under the jetways is the JETWAY STRIP's, jetway-strip spec §6 Q3).

**THE CLUSTER MUST BE KNOWN AT PLANAR TIME.**  §16f's family census runs
in the object stage, which runs after the design surface is emitted, so
a design surface that waited for it would be a round late.  The cluster
is therefore derived HERE from the pack partition the load stage already
read (``Airport.partition`` — the same ``units`` / ``contacts`` the
rebake plan carries), through
``airport.placement_family.plan_clusters`` — the SAME
``_clusters`` law the object stage applies to its own candidates, asked
of the plan instead.  One law, two readers; a second derivation of "what
is one terminal" is the census-wrapper defect in geometry
(RULINGS 2026-08-30l).

**WHAT THIS MODULE OWNS.**  The DERIVATION only.  The pad faces the
union stands on, the union polygon and the apron reach are
``constraints/pads.py``'s: ``constraints`` may not import ``planar``
(the layering twin), so the clusters travel the way the pack partition
and the groups already do — computed once at load and carried on
``Airport.clusters``, read from there by every consumer.

**THE PAD IS THE PADS.**  §30 (4) says "one ``building`` pad over the
family's footprint union".  What this module returns is the set of
emitted rigid FACES the union stands on, and
``constraints/pads.py`` prices them as ONE plane — the pad law's own
rows (``pad_flats`` at cap 0 over the merged rim, the hard 1 % ceiling,
one frontage fit).  No new polygon is minted into the planar map: the
union of the cluster's own pad faces IS the footprint union the pack
authored, and a synthesised outline would be a new shape class every
consumer of §28 / §30 would have to be censused against for no
measurable gain (see the MEASURED block of the spec).

No mesh, no environment: the planar map, the law and the airport.
"""
from __future__ import annotations

import typing as _t

from ..airport import frame_entry as _frame_entry
from ..airport.cluster_profile import ProfileLaw
from ..airport.placement_family import PlanCluster, plan_clusters
from ..geom import deck_shades as _geom_deck_shades
from ..law import Law
from ..model.airport import Airport
from ..law.tables import footprint_touch_m

__all__ = ["cluster_min_m2", "clusters", "PlanCluster", "deck_shades",
           "connector_verdicts", "profile_law"]

#: The derivation is O(bodies^2) inside a unit and the constraint pass
#: asks for it once per generator.  A tiny memo keyed on the airport
#: object keeps the answer one derivation in fact as well as in law; two
#: entries cover a build's airport and a twin's fixture.
_MEMO: list[tuple[int, _t.Any, _t.Any, float, tuple[PlanCluster, ...]]] = []
_MEMO_MAX = 2


def cluster_min_m2(law: Law) -> float:
    """``[placement] cluster_pad_min_m2`` — ONE derivation site.  §16g (9)
    (owner RULINGS 2026-09-14x) NARROWS it: it no longer filters the
    cluster POPULATION (that was the second population the object stage
    never shared), only the threshold a cluster gets a §30 (4) cluster
    PAD PLANE at.  0 disarms the cluster pad and leaves every pad its own
    plane."""
    return float(law.tables.structures.placement.cluster_pad_min_m2)


def profile_law(law: Law) -> ProfileLaw:
    """base-profile spec §1 (3): the five EXISTING law keys the composed
    base read needs — ONE derivation site, each at its own key (the read
    introduces no number here; ``[base_profile]``'s four live in
    ``obj8.ResourceCache.base_profile``).

    ``roof_support_fraction`` 0 disarms the composed roof test, and the
    members' own verdicts then stand — the per-member UPPER BOUND §1 (3)
    names, which is what the §6 STOP was measured at."""
    st = law.tables.structures
    return ProfileLaw(
        pad_terrace_floor_m=float(law.tables.emit.terrace.pad_terrace_floor_m),
        pad_frontage_m=float(law.tables.emit.design.pad_frontage_m),
        roof_support_fraction=float(st.base_profile.roof_support_fraction),
        contact_band_m=float(st.basin.contact_band_m),
        min_distinct_spacing_m=float(law.tables.emit.identity.min_distinct_spacing_m),
        input_quantum_m=float(_frame_entry.quantum(law)))


def _chain_min_height_m(law: Law) -> float:
    """§16g (10) (4): ``[placement] chain_min_height_m`` — ONE derivation
    site.  0 lets every body chain, as it did before 14ah."""
    return float(law.tables.structures.placement.chain_min_height_m)


def _sheet_chain_min_fraction(law: Law) -> float:
    """§16g (10) (4) AMENDED (owner RULINGS 2026-09-27a (1), issue #69):
    ``[placement] sheet_chain_min_fraction`` — ONE derivation site.  0
    leaves every sheet a leaf, as 14ah read it."""
    return float(getattr(law.tables.structures.placement,
                         "sheet_chain_min_fraction", 0.0))


def _outline_law(law: Law) -> tuple[float, float, float]:
    """§16g (10) (2) AMENDED (issue #73): ``[placement] post_max_area_m2``,
    ``post_max_extent_m``, ``flat_line_max_width_m`` — ONE derivation
    site.  Posts and flat lines chain but draw no pad outline."""
    pl = law.tables.structures.placement
    return (float(getattr(pl, "post_max_area_m2", 0.0)),
            float(getattr(pl, "post_max_extent_m", 0.0)),
            float(getattr(pl, "flat_line_max_width_m", 0.0)))


def _evidence_law(law: Law) -> tuple[float, float, float]:
    """§16g (10) (12) (issue #101; owner RULINGS 2026-10-02v (3)): the three
    ``[placement]`` keys the PAD-ADMISSION MEASUREMENT needs —
    ``tall_member_min_extent_m``, ``evidence_min_height_m``,
    ``evidence_min_coverage`` — ONE derivation site.  The four the GATE is
    judged at are ``law.tables.pad_admission`` (``law/tables.py``), read by
    the mint and the census; this triple is read once, here, where the
    cluster is derived."""
    pl = law.tables.structures.placement
    return (float(getattr(pl, "tall_member_min_extent_m", 0.0)),
            float(getattr(pl, "evidence_min_height_m", 0.0)),
            float(getattr(pl, "evidence_min_coverage", 0.0)))


def _floor_split_m(law: Law) -> float:
    """§16g (10) (1): ``[placement] floor_split_m`` — ONE derivation
    site.  0 leaves a touching chain one cluster however its floors
    stand."""
    return float(law.tables.structures.placement.floor_split_m)


def connector_verdicts(airport: Airport, law: Law, pool: _t.Any = None) -> tuple:
    """unit-platform spec §2 (owner RULINGS 2026-09-28a (2)): THE ONE
    CONNECTOR VERDICT for this airport's pack — every §16g (6) connector
    SOLID or CUT (``airport.footprint_connector.solid_connectors``).

    Read off the plan's own stamp where the pipeline put one; otherwise
    derived here on the DEM (the only ground at planar time), which is
    what a replay of a capture taken before the stamp does.  The pipeline
    stamps the SAME result on the partition, so the rebake plan carries it
    to the object stage and the two readers cannot disagree.

    ``pool`` (the pack stage's work pool, issue #362) reads the topology's
    contacts and sheets; the verdicts are the ones no pool gives."""
    from ..airport.footprint_connector import solid_connectors, verdicts_of
    part = getattr(airport, "partition", None)
    if part is None or not getattr(part, "units", ()):
        return ()
    got = verdicts_of(part)
    if got is not None:
        return got
    pl = law.tables.structures.placement
    to_xy = airport.frame.entry()

    def _ground(lat: float, lon: float) -> "float | None":
        x, y = to_xy(lon, lat)
        try:
            z = airport.dem.z(x, y)
        except Exception:
            return None
        if z is None:
            return None
        z = float(z)
        return None if z != z else z
    counts: dict = {}
    got = solid_connectors(
        part, _ground, touch_m=footprint_touch_m(law),
        span_m=float(pl.connector_span_m),
        visual_m=float(law.tables.emit.cockpit.visual_m),
        chain_min_height_m=_chain_min_height_m(law),
        gap_max_m=float(getattr(pl, "connector_solid_gap_m", 0.0)),
        step_max_m=float(pl.connector_step_max_m),
        sheet_chain_min_fraction=_sheet_chain_min_fraction(law),
        counts=counts, pool=pool,
        thin_ratio=float(getattr(pl, "connector_thin_ratio", 0.0)))  # 12-04g
    WHY.update({k: v for k, v in counts.items()})
    return got


#: §16g (8)/(9) (owner RULINGS 2026-09-14w): WHY a derivation came out
#: empty — the gate that closed, so a silent ``()`` is never mistaken for
#: "this airport has no terminal".  Read by the build's own say-line.
WHY: dict[str, object] = {}


def clusters(airport: Airport, law: Law, pool: _t.Any = None
             ) -> tuple[PlanCluster, ...]:
    """§16g (9)'s ONE POPULATION for this airport's pack, or ``()`` where
    the law is disarmed or no pack was read.

    Every connected footprint chain of every unit, split at a floor —
    NOT the two families §16f's gates used to leave.  The size threshold
    that used to live here is :func:`cluster_min_m2` and belongs to the
    cluster PAD PLANE alone.

    ``pool`` is the pack stage's work pool (issue #362), handed to
    ``plan_clusters`` — never part of the memo key or of any value."""
    eps = footprint_touch_m(law)
    split = _floor_split_m(law)
    tall = _chain_min_height_m(law)
    sheet = _sheet_chain_min_fraction(law)
    olaw = _outline_law(law)
    elaw = _evidence_law(law)
    part = getattr(airport, "partition", None)
    WHY.clear()
    WHY.update(min_m2=cluster_min_m2(law), touch_m=eps, floor_split_m=split,
               chain_min_height_m=tall,
               partition=part is not None,
               units=len(getattr(part, "units", ()) or ()))
    if eps <= 0.0 or part is None or not getattr(part, "units", ()):
        WHY["gate"] = ("law disarmed (footprint_touch_m 0)" if eps <= 0.0
                       else "no pack partition" if part is None
                       else "partition carries no units")
        return ()
    # unit-platform spec §2: every NOT-solid connector is cut out of the
    # chain, by the ONE verdict the object stage reads too
    from ..airport.footprint_connector import cut_pids, free_linear_pids, linear_pids
    verdicts = connector_verdicts(airport, law)
    pl = law.tables.structures.placement
    # #2383: a long deck on piers alone in its unit is linear too (29v (1))
    free = free_linear_pids(part, float(pl.connector_span_m),
                            float(getattr(pl, "connector_solid_gap_m", 0.0)),
                            tall, olaw)
    # owner RULINGS 2026-12-04c (1) / 12-04g: a cut long thin connector
    # leaves its chains with its supports, as at the object stage
    from ..airport.connector_track import track_cut
    tracks = track_cut(part, verdicts) if verdicts else frozenset()
    cut = cut_pids(verdicts) | tracks | free
    linear = (linear_pids(verdicts) | (tracks - cut_pids(verdicts))
              | free)   # RULINGS 2026-09-29v (1)
    WHY["free_linear_pids"] = len(free)
    WHY["connectors_cut"] = sum(1 for v in verdicts if not v.solid)
    WHY["connectors_solid"] = sum(1 for v in verdicts if v.solid)
    plaw = profile_law(law)
    key = id(airport)
    for k, ap, m0, e0, got in _MEMO:
        if (k == key and ap is airport
                and m0 == (split, tall, sheet, cut, linear, olaw, plaw,
                           elaw)
                and e0 == eps):
            return got
    counts: dict = {}
    got = tuple(plan_clusters(part, eps, floor_split_m=split,
                              chain_min_height_m=tall, counts=counts,
                              sheet_chain_min_fraction=sheet, cut=cut,
                              linear=linear, outline_law=olaw,
                              profile_law=plaw, evidence_law=elaw,
                              pool=pool))
    WHY["connectors_cut_out"] = counts.get("cluster_connectors_cut_out", 0)
    WHY["decks_cut_out"] = counts.get("cluster_decks_cut_out", 0)
    WHY["floor_splits"] = counts.get("cluster_floor_splits", 0)
    WHY["clusters"] = len(got)
    WHY["with_rings"] = sum(1 for c in got if c.rings)
    WHY["leaf_bodies"] = counts.get("cluster_leaf_bodies", 0)
    WHY["sheet_links"] = counts.get("cluster_sheet_links", 0)
    WHY["walled_clusters"] = sum(1 for c in got if c.walled)
    if not got:
        WHY["gate"] = "plan_clusters: the partition's units hold no body"
    # §16g (10) (12), issue #101: the pad-admission measurement, SAID —
    # an unmeasured population must never be mistaken for one the gates
    # admitted (the ``cluster_no_height`` discipline)
    WHY["pad_evidence"] = sum(1 for c in got
                              if getattr(c, "evidence", None) is not None)
    WHY["tall_member_min_extent_m"] = elaw[0]
    WHY["evidence_min_height_m"] = elaw[1]
    WHY["base_profiles"] = sum(1 for c in got if c.base_profile)
    WHY["base_planes"] = sum(len(c.base_profile.get("planes") or ())
                             for c in got if c.base_profile)
    WHY["base_composition"] = ",".join(sorted(
        {c.composition for c in got if c.composition})) or "none"
    _MEMO.append((key, airport,
                  (split, tall, sheet, cut, linear, olaw, plaw, elaw),
                  eps, got))
    del _MEMO[:-_MEMO_MAX]
    return got


def deck_shades(airport: Airport) -> dict[str, object]:
    """THE WELDED DECKS (issue #14; ``welded-deck-spec.md`` §2 (1)) as the
    build and the sidecar say them: every ``flag`` member the load read
    (``airport/deck_signature.welded_deck``, stamped on
    ``Airport.partition``) with its ratio and its shade's area, and the
    union's area in the planar frame — read through ``geom.deck_shades``,
    the ONE reading both pad readers subtract.  ``classify`` and
    ``constraints`` may not import ``planar``, which is why the reading
    itself lives in ``geom`` and this is its report."""
    part = getattr(airport, "partition", None)
    rows: list[dict[str, object]] = []
    for u in (getattr(part, "units", ()) or ()):
        for m in u.members:
            r = getattr(m, "deck_pier_ratio", None)
            if r is None and getattr(m, "deck_shade_ring", None) is None:
                continue
            rows.append({"unit": u.id, "member": m.id,
                         "resource": m.resource.rsplit("/", 1)[-1],
                         "ratio": None if r is None else round(float(r), 4),
                         "deck": getattr(m, "deck_shade_ring", None) is not None})
    union = _geom_deck_shades(part, airport.frame.entry()) if part is not None else None
    return {"members": rows, "shades": sum(1 for q in rows if q["deck"]),
            "area_m2": round(float(union.area), 1) if union is not None else 0.0}
