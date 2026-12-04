"""Twins for §16g (9) ONE POPULATION and §16g (10) THE PAD IS THE CLUSTER
(owner RULINGS 2026-09-14x / 14z) — lane ``v2padcluster``.

Owner, verbatim: *"pads must match building clusters, no building, or
cluster can span multiple pads, if it does, it means we didn't identify
the building shape or cluster correctly.  They should match exactly."*

Four laws, four twins:

1. (9) ONE POPULATION — ``plan_clusters`` has no ``FAMILY_*`` gate and no
   area gate: every connected footprint chain is a cluster, singletons
   included.  ``cluster_pad_min_m2`` keeps only its threshold job.
2. (10) (1) A CLUSTER IS ONE BUILDING — a touching chain splits where two
   GROUND-CONTACT bodies' authored ground floors differ by more than
   ``floor_split_m``; an ELEVATED body (no ground-contact component)
   chains by touch alone, because splitting on its lowest component
   splits a tall building per storey (HECA 2,677 -> 20,203, MEASURED).
3. (10) (2) THE PAD IS DERIVED FROM THE CLUSTER — one pad per cluster,
   its outline union; the footprints no cluster covers are the fallback;
   ``pad_from_cluster = false`` is the identity.
4. (10) (3) ``pad_cluster_mismatch`` — CRITICAL, and 0 is the bar.
"""
from __future__ import annotations

from auto_patch_v2.airport.placement_family import plan_clusters
from auto_patch_v2.law import Law

from test_v2connector import (_blk, _chain, _lat, _PMember, _PPart,  # noqa: E402
                             _PPlan, _PUnit)


def _part(pid, la0, la1, *, base_y=0.0, footed=True, height=9.0,
          lo0=-3.0000, lo1=-2.9990):
    p = _PPart(pid, _blk(la0, la1, lo0, lo1))
    p.base_y = base_y
    #: §16g (10) (4): the component's own SOLID HEIGHT
    p.height_m = height
    # a GROUND-CONTACT component is one the plan gave FEET; an ELEVATED
    # one has none (``model/rebake.Part.feet``)
    p.feet = ((p.lat, p.lon, base_y),) if footed else ()
    p.rings = (((la0, lo0), (la1, lo0), (la1, lo1), (la0, lo1)),)
    return p


def _plan(members, contacts=()):
    return _PPlan([_PUnit("unit:0", members)], contacts)


TOUCH = 0.5


# ── (9) ONE POPULATION ──────────────────────────────────────────────────

def test_16g_9_the_family_gates_are_gone_and_a_lone_body_is_a_cluster():
    """§16g (9) (owner RULINGS 2026-09-14x): until 14x this applied
    ``FAMILY_MIN_MEMBERS`` (2 members), ``FAMILY_SHARE_MIN`` (half the
    unit's bodies) and ``cluster_pad_min_m2`` (5,000 m2), and returned
    TWO clusters at HECA while the object stage's §16g (7) chained the
    same bodies with no gate at all.  Two populations for "what is one
    building" is the census-wrapper defect in geometry.  There is now
    one: three bodies apart in plan are three clusters."""
    a = _PMember("objects/a.obj", [_part(1, _lat(0), _lat(10))])
    b = _PMember("objects/b.obj", [_part(2, _lat(100), _lat(110))])
    c = _PMember("objects/c.obj", [_part(3, _lat(200), _lat(210))])
    got = plan_clusters(_plan([a, b, c]), TOUCH)
    assert len(got) == 3, [q.id for q in got]
    assert all(q.bodies == 1 for q in got)
    # ... and every one of them carries its OUTLINE, which is what the
    # pad is derived from
    assert all(len(q.rings) == 1 for q in got)
    # the area threshold does NOT filter the population any more — these
    # blocks are ~10 x 84 m, far under ``cluster_pad_min_m2``
    assert all(q.area_m2 < 5000.0 for q in got)


def test_16g_9_touching_bodies_at_one_floor_are_ONE_cluster():
    """The other half of (9): the chain itself is unchanged — bodies
    whose footprints touch within ``footprint_touch_m`` and agree about
    their floor are ONE building, however many members they span."""
    a = _PMember("objects/a.obj", [_part(1, _lat(0), _lat(40))])
    b = _PMember("objects/b.obj", [_part(2, _lat(40), _lat(80))])
    got = plan_clusters(_plan([a, b], [(1, 2)]), TOUCH, floor_split_m=0.5)
    assert len(got) == 1 and got[0].bodies == 2, [q.id for q in got]
    assert got[0].footed == 2


# ── (10) (1) A CLUSTER IS ONE BUILDING ──────────────────────────────────

def test_r3_one_view_group_is_one_cluster_per_ground_floor():
    """#2383 R3 (the 607 floor split inside a footprint-view group): two
    touching FOOTED bodies whose ground floors differ by more than
    ``floor_split_m`` are two clusters even in one group -- the pad
    consumers read one floor per cluster (KMCI: the new terminal and its
    garage).  Within the split they are one; 0 disarms; two the view does
    not join stay two."""
    a = _PMember("objects/a.obj", [_part(1, _lat(0), _lat(40), base_y=0.0)])
    b = _PMember("objects/b.obj", [_part(2, _lat(40), _lat(80), base_y=3.0)])
    counts: dict = {}
    two = plan_clusters(_plan([a, b], [(1, 2)]), TOUCH, floor_split_m=0.5,
                        counts=counts)
    assert sorted(q.floors for q in two) == [(0.0,), (3.0,)]
    assert counts["cluster_floor_splits"] == 1
    assert len({q.id for q in two}) == 2
    one = plan_clusters(_plan([a, b], [(1, 2)]), TOUCH, floor_split_m=0.0)
    assert len(one) == 1 and sorted(one[0].floors) == [0.0, 3.0]
    b.parts[0].base_y = 0.4
    b.parts[0].feet = ((b.parts[0].lat, b.parts[0].lon, 0.4),)
    assert len(plan_clusters(_plan([a, b], [(1, 2)]), TOUCH, floor_split_m=0.5)) == 1
    assert len(plan_clusters(_plan([a, b]), TOUCH, floor_split_m=0.5)) == 2


def test_r3_touch_by_boxes_joins_what_the_contacts_left_out():
    """The plan's contacts are a SPANNING subset of the view's links: a
    third body at the first one's floor that touches it only in plan (no
    contact row) stays with it, and the one at another floor parts."""
    a = _PMember("objects/a.obj", [_part(1, _lat(0), _lat(40), base_y=0.0)])
    b = _PMember("objects/b.obj", [_part(2, _lat(40), _lat(80), base_y=3.0)])
    c = _PMember("objects/c.obj", [_part(3, _lat(-40), _lat(0), base_y=0.2)])
    got = plan_clusters(_plan([a, b, c], [(1, 2), (2, 3)]), TOUCH,
                        floor_split_m=0.5)
    assert sorted(sorted(q.members) for q in got) == [
        ["objects/a.obj", "objects/c.obj"], ["objects/b.obj"]]


def test_16g_10_1_an_ELEVATED_body_never_splits_a_tall_building():
    """§16g (10) (1) as 14z ruled it: the floor is the body's GROUND
    FLOOR — the lowest GROUND-CONTACT component's ``base_y`` — and the
    split is asked only where BOTH bodies have one.

    MEASURED at HECA: 15,875 of 24,165 plan bodies carry no footed
    component at all, and reading their lowest component as a floor took
    the airport from 2,677 clusters to 20,203 — a tall building split per
    storey, which is what 14z forbids.  Here a wall on the ground carries
    a roof authored 12 m up: ONE building."""
    wall = _PMember("objects/wall.obj",
                    [_part(1, _lat(0), _lat(40), base_y=0.0, footed=True)])
    roof = _PMember("objects/roof.obj",
                    [_part(2, _lat(0), _lat(40), base_y=12.0, footed=False)])
    got = plan_clusters(_plan([wall, roof], [(1, 2)]), TOUCH, floor_split_m=0.5)
    assert len(got) == 1, [(q.id, q.floors, q.footed) for q in got]
    assert got[0].bodies == 2 and got[0].footed == 1
    # the ELEVATED body's own floor is still recorded (it is its lowest
    # component), it is simply not a reason to split
    assert sorted(got[0].floors) == [0.0, 12.0]


def test_16g_10_1_the_ground_floor_is_the_lowest_FOOTED_component():
    """A body of several components takes the lowest component that has
    FEET, not the lowest component: a basement slab the plan judged
    elevated does not become the building's ground floor."""
    m = _PMember("objects/m.obj",
                 [_part(1, _lat(0), _lat(40), base_y=-6.0, footed=False),
                  _part(2, _lat(0), _lat(40), base_y=2.0, footed=True),
                  _part(3, _lat(0), _lat(40), base_y=9.0, footed=True)])
    got = plan_clusters(_plan([m], _chain([1, 2, 3])), TOUCH,
                        floor_split_m=0.5)
    assert len(got) == 1 and got[0].floors == (2.0,), got[0].floors


# ── (10) (2) THE PAD IS DERIVED FROM THE CLUSTER ────────────────────────

class _Frame:
    """The identity transform, so a fixture's metres ARE its degrees."""

    def transformers(self):
        return (lambda lon, lat: (float(lon), float(lat)),
                lambda x, y: (float(y), float(x)))

    def entry(self):
        # §46: a fixture frame carries no law quantum, so ENTRY == exact
        return self.transformers()[0]


class _Cl:
    def __init__(self, cid, rings, area=20000.0, floors=(0.0,), walled=None):
        self.id = cid
        self.rings = tuple(rings)
        self.area_m2 = area
        self.floors = tuple(floors)
        self.boxes = ()
        self.bodies = len(self.floors)
        self.footed = len(self.floors)
        #: §16g (10) (7): how many member bodies are WALLED.  A cluster
        #: with none is a LEAF and mints no pad at all.
        self.walled = self.bodies if walled is None else int(walled)


def _sq(x0, y0, x1, y1):
    """A ring in the ``(lat, lon)`` spelling ``PlanCluster.rings`` uses."""
    return ((y0, x0), (y0, x1), (y1, x1), (y1, x0))


class _AP:
    frame = _Frame()

    def __init__(self, clusters, buildings=()):
        self.clusters = tuple(clusters)
        self.buildings = tuple(buildings)
        self.dsf_objects = ()


def _armed(law):
    """The ARMED law: ``[placement] pad_from_cluster = true``.  It SHIPS
    false on main (RULINGS 2026-09-14as — the derived pads are held for the
    owner's HECA read), so the twins that read the derivation arm it
    themselves; the identity twin below arms and disarms explicitly."""
    import dataclasses as _dc
    on = _dc.replace(law.tables.structures.placement, pad_from_cluster=True)
    st = _dc.replace(law.tables.structures, placement=on)
    return _dc.replace(law, tables=_dc.replace(law.tables, structures=st))


def test_16g_10_2_one_pad_per_cluster_and_touching_clusters_are_not_merged():
    """§16g (10) (2): the ``building`` pad is DERIVED from the cluster —
    one pad per cluster, its outline union.

    The load-bearing half is that two TOUCHING clusters are NOT unioned
    into one pad: the pre-14x derivation ran one ``unary_union`` over
    every admitted footprint and its connected parts were the pads, so a
    building at a different floor sharing a wall with its neighbour came
    out as one pad with one level.  Under (10) they are two buildings,
    two pads, and the step between them is §23's declared terrace."""
    from auto_patch_v2.classify.evidence import _cluster_pads
    law = _armed(Law.for_airport("ZZZZ"))
    ap = _AP([_Cl("unit:0#0", [_sq(0.0, 0.0, 40.0, 40.0)], floors=(0.0,)),
              _Cl("unit:0#1", [_sq(40.0, 0.0, 80.0, 40.0)], floors=(3.0,))])
    got = _cluster_pads(ap, law)
    assert len(got) == 2, [g.bounds for g in got]
    assert sorted(round(g.area) for g in got) == [1600, 1600]
    # one cluster of two touching bodies IS one pad (its own outline
    # union), which is the other direction of the same rule
    ap2 = _AP([_Cl("unit:0#0", [_sq(0.0, 0.0, 40.0, 40.0),
                                _sq(40.0, 0.0, 80.0, 40.0)])])
    got2 = _cluster_pads(ap2, law)
    assert len(got2) == 1 and round(got2[0].area) == 3200


def test_16g_10_2_pad_from_cluster_false_is_the_identity():
    """The matched BASE ARM: ``[placement] pad_from_cluster = false``
    derives no cluster pad at all and ``_pads`` falls back to the
    pre-14x reading over the admitted footprints."""
    import dataclasses as _dc

    from auto_patch_v2.classify.evidence import CLUSTER_PADS, _cluster_pads
    law = _armed(Law.for_airport("ZZZZ"))
    off = _dc.replace(
        law.tables.structures.placement, pad_from_cluster=False)
    st = _dc.replace(law.tables.structures, placement=off)
    tables = _dc.replace(law.tables, structures=st)
    law_off = _dc.replace(law, tables=tables)
    ap = _AP([_Cl("unit:0#0", [_sq(0.0, 0.0, 40.0, 40.0)])])
    assert _cluster_pads(ap, law) != []
    assert _cluster_pads(ap, law_off) == []
    assert CLUSTER_PADS.get("disarmed") is True


def test_16g_10_2_a_cluster_with_no_outline_is_skipped_and_counted():
    """A plan written before §16g (7) (1)'s ring field carries no
    outline.  A box union is not a footprint (13ci measured what pricing
    one costs), so such a cluster mints NO pad and the count says so —
    the build then falls back to the footprint cache and is not silently
    reading boxes as buildings."""
    from auto_patch_v2.classify.evidence import CLUSTER_PADS, _cluster_pads
    law = _armed(Law.for_airport("ZZZZ"))
    got = _cluster_pads(_AP([_Cl("unit:0#0", [])]), law)
    assert got == [] and CLUSTER_PADS["no_rings"] == 1


# ── (10) (3) pad_cluster_mismatch ───────────────────────────────────────

def test_16g_10_3_the_mismatch_family_is_registered_and_priced():
    """§16g (10) (3): CRITICAL, and the census must be able to say 0.

    The family is SIDECAR-DECLARED (the outlines live in the rebake plan,
    which no patch carries), so the twin is over the contract: the family
    is registered in both registers, and the check turns each declared
    record into exactly one row."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    import check_grade as cg

    assert "pad_cluster_mismatch" in {k for k, _t, _b in cg.LAW_FAMILIES}
    assert cg.SIDECAR_LAW_KEYS["pad_cluster_mismatch"] == "pad_cluster_mismatch"
    assert cg._check_pad_cluster_mismatch(None) == []
    assert cg._check_pad_cluster_mismatch([]) == []
    rows = cg._check_pad_cluster_mismatch([
        {"kind": "pad_spans_clusters", "ref": "building7",
         "others": ["unit:0#0", "unit:0#3"], "lat": 30.1, "lon": 31.4},
        {"kind": "cluster_spans_pads", "ref": "unit:1#2",
         "others": ["building8", "building9"], "lat": 30.2, "lon": 31.5}])
    assert len(rows) == 2
    assert rows[0].way_a.ref.startswith("pad_spans_clusters:building7")
    assert (rows[0].lat, rows[0].lon) == (30.1, 31.4)
    assert all(r.way_a.tags["role"] == "object_pad" for r in rows)


# ── (4) WHAT CHAINS: the footprint view's L1/L2 links (stage 4); the leaf
#    rule (a thin piece or a ground sheet links nothing) lives in
#    ``footprint_view`` and its twins (``test_footprint_view``) ──────────────

# ── (5) A DERIVED PAD NEVER TAKES AIRSIDE GROUND ────────────────────────

def test_16g_10_5_the_pad_is_clipped_by_airside_and_a_pad_wholly_on_it_is_dropped():
    """§16g (10) (5) (owner RULINGS 2026-09-14ah): the pad polygon is the
    cluster's outline CLIPPED by every airside face, and a cluster wholly
    on airside pavement gets NO pad — its bodies seat on the pavement.

    MEASURED without it (lane round 2): 502,561 m2 of new hard flat pad,
    94,795 m2 of it taken out of the apron, moved 13,637 of 21,534
    airside vertices — the runway itself 1,110 of 3,426, worst 4.38 m."""
    from shapely.geometry import box as _sbox
    from auto_patch_v2.geom import cluster_outlines
    apron = _sbox(20.0, 0.0, 200.0, 40.0)          # the "airside"
    half = _Cl("unit:0#0", [_sq(0.0, 0.0, 40.0, 40.0)])
    onit = _Cl("unit:0#1", [_sq(60.0, 0.0, 100.0, 40.0)])
    ident = lambda lo, la: (float(lo), float(la))   # noqa: E731
    free, c0 = cluster_outlines([half, onit], ident, 0.0)
    assert len(free) == 2 and c0["on_airside"] == 0
    got, counts = cluster_outlines([half, onit], ident, 0.0, airside=apron)
    assert counts["on_airside"] == 1 and counts["clipped"] == 1
    assert [cid for cid, _c, _g in got] == ["unit:0#0"]
    assert round(got[0][2].area) == 800            # 0..20 of a 40 x 40
    assert got[0][2].intersection(apron).area == 0.0


def test_16g_10_5_a_cluster_in_two_pieces_is_SPLIT_at_the_pieces():
    """§16g (10) (5): "a cluster whose outline is in more than one piece
    is SPLIT at the pieces (each a cluster with its own pad)" — the lever
    round 2 named and did not arm.  Its 41 residual
    ``cluster_spans_pads`` rows were exactly this class.

    Each piece takes ``<cluster id>/<k>``; a cluster in ONE piece keeps
    its own id, so nothing renames where the rule does not bite."""
    from auto_patch_v2.geom import cluster_outlines
    ident = lambda lo, la: (float(lo), float(la))   # noqa: E731
    apart = _Cl("unit:0#0", [_sq(0.0, 0.0, 40.0, 40.0),
                             _sq(900.0, 0.0, 940.0, 40.0)])
    got, counts = cluster_outlines([apart], ident, 0.5)
    assert [cid for cid, _c, _g in got] == ["unit:0#0/0", "unit:0#0/1"]
    assert counts["still_in_pieces"] == 1
    one = _Cl("unit:0#1", [_sq(0.0, 0.0, 40.0, 40.0)])
    got2, _c2 = cluster_outlines([one], ident, 0.5)
    assert [cid for cid, _c, _g in got2] == ["unit:0#1"]


# ── (6) THE PAD WELDS TO THE AIRSIDE ────────────────────────────────────

def test_16g_10_6_pad_airside_weld_fires_only_where_the_SKIRT_cannot_reach():
    """§16g (10) (6) (owner RULINGS 2026-09-14ai), threshold restated by
    14aj (8): a pad sharing an edge with airside is pulled to the
    airside's level there — the airside is the datum and never yields —
    and the pad may BEND to reach it within its own slope ceiling.  The
    row fires only where even that cannot reach.

    The step ACROSS the weld is 0 by construction (09-01g: contact =
    value, one node one value), which is why this prices the pad's
    SHARED vertex against its own other vertices at ``pad_slope_max·d``.

    THE FIRST READING (a least-squares plane residual against
    ``hard_tol_m``) MEASURED THE WRONG THING and is deleted: under (8)
    that residual IS the bend the law allows, and HECA read 16 rows at
    DISARM against 36 with the skirt — the instrument was counting the
    law working.

    Computed from the PATCH by node identity, so the twin is over the
    check: a pad whose shared corner sits inside 1 % of its own span
    reports nothing; the same pad with that corner lifted past it reports
    one row naming the airside way."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    import check_grade as cg

    assert "pad_airside_weld" in {k for k, _t, _b in cg.LAW_FAMILIES}

    # a 44 x 44 m pad, so 1 % of its own span is ~0.44 m
    nodes = {"1": (0.0000, 0.0000), "2": (0.0000, 0.0004),
             "3": (0.0004, 0.0004), "4": (0.0004, 0.0000),
             "5": (0.0000, 0.0008), "6": (0.0004, 0.0008)}

    def ll(lat, lon):
        return (lon * 111320.0, lat * 110540.0)

    def pad(zs):
        return cg.Way("w1", "building", "building1", "", ["1", "2", "3", "4"],
                      list(zs), {"role": "building"})
    apron = cg.Way("w2", "apron", "apronA", "", ["2", "5", "6", "3"],
                   [10.0, 10.0, 10.0, 10.0], {"role": "apron"})
    # the shared edge is nodes 2 and 3; a 0.20 m bend is INSIDE the cap
    inside = cg._check_pad_airside_weld(
        [pad([10.0, 10.2, 10.0, 10.0]), apron], nodes, ll, 0.01, 0.02)
    assert inside == [], inside
    # ... and a 2 m one is not
    over = cg._check_pad_airside_weld(
        [pad([10.0, 12.0, 10.0, 10.0]), apron], nodes, ll, 0.01, 0.02)
    assert len(over) == 1, over
    assert over[0].way_a.ref.startswith("building1 -> apronA")
    assert over[0].de_m > 0.0
    assert (over[0].lat, over[0].lon) == nodes["2"]
    # a disarmed cap reports nothing, and a pad sharing NOTHING with
    # airside is never a row
    assert cg._check_pad_airside_weld(
        [pad([10.0, 12.0, 10.0, 10.0]), apron], nodes, ll, 0.0, 0.02) == []
    lone = cg.Way("w3", "building", "building9", "",
                  ["1", "4"], [10.0, 12.0], {"role": "building"})
    assert cg._check_pad_airside_weld([lone], nodes, ll, 0.01, 0.02) == []


def test_16g_10_11_a_cluster_piece_is_one_pad_ref_and_the_census_joins_on_it():
    """§16g (10) (11) (lane ``v2padqp``): ONE cluster piece is ONE pad
    REF, whatever the mint's own gates cut it into, and every reader of
    the pad joins on that BASE ref.

    ``_pads`` used to give each piece of a re-cut part its own
    ``building{N}``, so one cluster stood on two pads — the
    ``pad_cluster_mismatch`` (10) forbids (11 of HECA's 12 rows and all 3
    of LEMD's, the T4 terminal that carries the owner's garage among
    them).  The surplus pieces now take the tree's own split spelling
    ``ref#k`` (``classify/roles`` :718), and
    ``constraints.cluster_pad._base_ref`` is the join every other
    consumer already uses (``publication`` :597/:672)."""
    from shapely.geometry import Polygon

    from auto_patch_v2.classify.evidence import _pads
    from auto_patch_v2.constraints.cluster_pad import _base_ref
    law = _armed(Law.for_airport("ZZZZ"))

    class _R:
        class buildings:
            sources = ("osm",)

    class _B:
        def __init__(self, outer):
            self.source = "osm"
            self.outer = outer
            self.holes = ()

    # ONE admitted footprint, cut in two by the runway difference: one
    # ref, one `#1`, never two independent pads
    ring = ((0.0, 0.0), (0.0, 120.0), (60.0, 120.0), (60.0, 0.0))
    ap = _AP([], buildings=(_B(ring),))
    runway = Polygon([(-10.0, 55.0), (70.0, 55.0), (70.0, 65.0), (-10.0, 65.0)])
    gate = Polygon([(-500.0, -500.0), (-500.0, 500.0), (500.0, 500.0), (500.0, -500.0)])
    pads, _dropped, _sk = _pads(ap, _R, 100.0, gate, runway, runway, law=law)
    refs = [r for r, _g in pads]
    assert len(pads) == 2, pads
    assert refs == ["building1", "building1#1"], refs
    assert {_base_ref(r) for r in refs} == {"building1"}
    assert _base_ref("building38") == _base_ref("building38#1") == "building38"


# ── #2383 R1: A DECK LEAVES ITS GROUP FOR THE PAD ──────────────────────

def _deck_joined(kind):
    """Two buildings in two units joined by a deck member in a third: the
    deck touches both, so the footprint view reads ONE group."""
    from test_v2connector import _PUnit as _U
    a = _PMember("objects/a.obj", [_part(1, _lat(0), _lat(40))])
    d = _PMember("objects/deck.obj", [_part(2, _lat(40), _lat(80), base_y=6.0)])
    d.deck_kind = kind
    b = _PMember("objects/b.obj", [_part(3, _lat(80), _lat(120))])
    return _PPlan([_U("unit:0", [a]), _U("unit:1", [d]), _U("unit:2", [b])],
                  [(1, 2), (2, 3)])


def test_r1_a_deck_by_verdict_leaves_its_group_a_leaf_of_its_own():
    """#2383 R1 (14ah §16g (10) (4), 14aj (7) under 12-02a): a body whose
    member is a deck by the object stage's verdict joins no two units'
    pads.  KATL Terminal F: signature decks joined units 304/312/323 into
    one 70,358 m2 cluster.  The deck is a single-body cluster, never
    walled -- the pad mint drops it as a leaf -- and the two buildings
    are two clusters."""
    counts: dict = {}
    got = plan_clusters(_deck_joined("signature"), TOUCH,
                        chain_min_height_m=2.5, counts=counts)
    assert len(got) == 3, [q.members for q in got]
    assert counts["cluster_decks_cut_out"] == 1
    assert "cluster_connectors_cut_out" not in counts
    deck = [q for q in got if q.members == ("objects/deck.obj",)]
    assert len(deck) == 1 and deck[0].walled == 0 and deck[0].bodies == 1
    assert all(q.walled == 1 for q in got if q is not deck[0])


def test_r1_a_deck_candidate_is_no_verdict_and_stays_in_its_group():
    """The twin: ``deck_kind == 'candidate'`` is the signature pass saying
    the member HAS a plate, not a verdict (spjcpads) -- one cluster."""
    counts: dict = {}
    got = plan_clusters(_deck_joined("candidate"), TOUCH,
                        chain_min_height_m=2.5, counts=counts)
    assert len(got) == 1 and got[0].bodies == 3
    assert "cluster_decks_cut_out" not in counts


def test_r1_a_roof_stays_in_its_buildings_group_a_deck_roof_is_a_leaf():
    """12-03a twin: a roof sitting on its building's top is that
    building's (one cluster, two bodies); the same roof by DECK verdict
    leaves the pad's group and the building keeps its own cluster."""
    wall = _PMember("objects/wall.obj",
                    [_part(1, _lat(0), _lat(40), base_y=0.0, footed=True)])
    roof = _PMember("objects/roof.obj",
                    [_part(2, _lat(0), _lat(40), base_y=9.0, footed=False)])
    got = plan_clusters(_plan([wall, roof], [(1, 2)]), TOUCH,
                        chain_min_height_m=2.5)
    assert len(got) == 1 and got[0].bodies == 2
    roof.deck_kind = "signature"
    counts: dict = {}
    got = plan_clusters(_plan([wall, roof], [(1, 2)]), TOUCH,
                        chain_min_height_m=2.5, counts=counts)
    assert sorted((q.members, q.walled) for q in got) == [
        (("objects/roof.obj",), 0), (("objects/wall.obj",), 1)]
    assert counts["cluster_decks_cut_out"] == 1


def test_r1_the_pad_mint_drops_the_deck_as_a_leaf():
    """The deck's single-body cluster mints no pad: ``cluster_outlines``
    counts it ``leaf_dropped`` and pads the two buildings apart."""
    from auto_patch_v2.geom import cluster_outlines
    got = plan_clusters(_deck_joined("signature"), TOUCH,
                        chain_min_height_m=2.5)
    pads, n = cluster_outlines(got, lambda lo, la: ((lo + 3.0) * 84_000.0,
                                                   (la - 41.0) * 111_132.0),
                               TOUCH, walled_only=True)
    assert n["leaf_dropped"] == 1 and len(pads) == 2


def test_r3_a_run_of_post_feet_at_one_level_is_one_cluster_not_one_per_foot():
    """RULINGS 2026-12-03e: "a series of posts feet would be on one pad not
    dozens".  A hall on the ground and a canopy's six post bodies 4 m up,
    each touching the next: two clusters -- the hall, and the posts
    together -- never one per foot."""
    hall = _PMember("objects/hall.obj", [_part(1, _lat(0), _lat(40), base_y=0.0)])
    posts = [_PMember(f"objects/post{i}.obj",
                      [_part(10 + i, _lat(40 + 5 * i), _lat(45 + 5 * i), base_y=4.0,
                             height=3.0)]) for i in range(6)]
    links = [(1, 10)] + [(10 + i, 11 + i) for i in range(5)]
    counts: dict = {}
    got = plan_clusters(_plan([hall] + posts, links), TOUCH, floor_split_m=0.5,
                        counts=counts)
    assert sorted(q.bodies for q in got) == [1, 6]
    assert counts["cluster_floor_splits"] == 1
