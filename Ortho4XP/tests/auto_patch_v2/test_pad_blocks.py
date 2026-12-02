"""Flat-pad spec §2 as ruled 2026-09-30r (issue #111, Q-111b option (1)):
the terminal OBJECT is cut into flat blocks at its narrowest necks.  Twins
for the band, the neck cut, the jetway-bay floor, the per-block terrace
declaration (the strip the mint leaves between two blocks' floors), the
more-than-``frontage_blocks_max`` STOP, the block ref grammar and the
object-stage cut (``airport/pad_block_seat``)."""
from __future__ import annotations

import types

import numpy as np
from shapely.geometry import LineString, Point, Polygon, box

from auto_patch_v2.model.planar import block_of, block_ref, unit_ref_of
from auto_patch_v2.planar.pad_blocks import (arc_distance, band, bisect_blocks,
                                             hold_mask, reach)

from test_v2connector import ContactView  # noqa: E402


A = 0.015            # the apron hard cap
MARGIN = 0.3
BAY = 40.0


def _frontage(P: Polygon, z_of, step: float = 2.0):
    """Every ring sample of ``P`` as a contact with ground ``z_of(x, y)``
    and its ring position."""
    ring = P.exterior
    n = int(ring.length // step)
    C = np.asarray([ring.interpolate(i * ring.length / n).coords[0] for i in range(n)])
    S = np.arange(n) * ring.length / n
    z = np.asarray([z_of(x, y) for x, y in C])
    return C, S, z, float(ring.length)


def _dumbbell() -> Polygon:
    """Two 200 x 100 m halls joined by a 20 m wide, 60 m long neck."""
    return (box(0, 0, 200, 100).union(box(260, 0, 460, 100))
            .union(box(200, 40, 260, 60)))


def test_reach_is_never_negative_and_band_is_closed_along_the_ring():
    C = np.array([[0.0, 0.0], [10.0, 0.0]])
    Q = np.array([[0.0, 5.0]])
    r = reach(C, Q, np.array([-MARGIN]), A)
    assert r.min() >= 0.0                      # a*5 - 0.3 < 0 -> clamped
    z = np.array([10.0, 20.0])
    S = np.array([0.0, 10.0])
    L, U = band(z, np.array([1.0, 1.0]), S, 1000.0, A)
    # each contact is bounded by the other within a * 10 m along the ring
    assert L[0] >= 19.0 - A * 10.0 - 1e-9 and U[1] <= 11.0 + A * 10.0 + 1e-9
    assert arc_distance(np.array([1.0]), np.array([99.0]), 100.0)[0, 0] == 2.0


def test_the_cut_is_at_the_neck():
    P = _dumbbell()
    C, S, z, per = _frontage(P, lambda x, y: 100.0 + (3.0 if x > 230.0 else 0.0))
    r = np.full(len(C), 0.5)
    L, U = band(z, r, S, per, A)
    pieces, cuts, necks, ok = bisect_blocks(
        P, C, L, U, z, margin=MARGIN, bay_m=BAY, max_blocks=5,
        neck=lambda s: s.length, seeds=400, dirs=8)
    assert ok and len(pieces) == 2 and len(cuts) == 1
    # the chord crosses the 20 m neck, not a 100 m hall
    assert cuts[0].length <= 20.0 + 1e-6
    assert 200.0 - 1e-6 <= cuts[0].centroid.x <= 260.0 + 1e-6


def test_one_level_is_one_block():
    P = _dumbbell()
    C, S, z, per = _frontage(P, lambda x, y: 100.0)
    L, U = band(z, np.full(len(C), 0.5), S, per, A)
    pieces, cuts, _n, ok = bisect_blocks(P, C, L, U, z, margin=MARGIN, bay_m=BAY,
                                         max_blocks=5, neck=lambda s: s.length,
                                         seeds=200, dirs=6)
    assert ok and len(pieces) == 1 and not cuts


def test_no_block_smaller_than_a_jetway_bay():
    # a 30 m stub at another level: splitting it off would leave a block
    # under a bay, so the unit cannot split there
    P = box(0, 0, 300, 100).union(box(300, 40, 330, 60))
    C, S, z, per = _frontage(P, lambda x, y: 100.0 + (3.0 if x > 300.0 else 0.0))
    L, U = band(z, np.full(len(C), 0.2), S, per, A)
    pieces, _c, _n, ok = bisect_blocks(P, C, L, U, z, margin=MARGIN, bay_m=BAY,
                                       max_blocks=5, neck=lambda s: s.length,
                                       seeds=300, dirs=8)
    assert all(g.area >= BAY * BAY for g in pieces)
    assert all(g.exterior.length >= BAY for g in pieces)


def test_more_than_the_cap_is_a_stop():
    # a 1,200 m bar rising 12 m with no reach: it needs more blocks than 3
    P = box(0, 0, 1200, 30).segmentize(20.0)   # a real ring has vertices to cut at
    C, S, z, per = _frontage(P, lambda x, y: 100.0 + 0.01 * x)
    L, U = band(z, np.zeros(len(C)), S, per, A)
    pieces, cuts, _n, ok = bisect_blocks(P, C, L, U, z, margin=MARGIN, bay_m=BAY,
                                         max_blocks=3, neck=lambda s: s.length,
                                         seeds=300, dirs=4)
    assert not ok and len(pieces) == 3 and len(cuts) == 2


def test_ramp_contacts_between_two_blocks():
    # two blocks 3 m apart: contacts within |dD| / (2a) = 100 m of the
    # other block's frontage are the ramp, never held
    S = np.arange(0.0, 400.0, 2.0)
    own = (S >= 200.0).astype(int)
    D = np.array([100.0, 103.0])
    L = np.full(len(S), -np.inf)
    U = np.full(len(S), np.inf)
    held, ramp = hold_mask(D, own, S, 10_000.0, L, U, A)
    # block 0's last contact is at 198 m, block 1's first at 200 m
    gap = (S > 100.0) & (S < 298.0)
    assert not held[gap].any() and held[~gap].all()
    assert (ramp == gap).all()


def test_block_ref_grammar():
    assert block_ref("building4", 2) == "building4/b2"
    assert block_of("building4/b2#collar") == ("building4", 2)
    assert block_of("building4") is None and block_of("a/bx") is None
    assert unit_ref_of("building4/b0#collar") == "building4"
    assert unit_ref_of("building4#collar") == "building4"


def test_strip_ref_grammar():
    """Spec §56 (3): the inter-block terrace strip is ``<unit>/b<k>#strip``
    — a bank like a collar, folded to its block by every grammar reader,
    and paired with its block's platform faces by its own rows."""
    from auto_patch_v2.model.planar import (is_bank_ref, is_collar_ref,
                                            is_strip_ref, pad_base_ref,
                                            platform_ref_of)
    r = "building4/b2#strip"
    assert is_strip_ref(r) and is_bank_ref(r) and not is_collar_ref(r)
    assert is_bank_ref("building4#collar") and not is_strip_ref("building4#collar")
    assert platform_ref_of(r) == "building4/b2"
    assert block_of(r) == ("building4", 2) and unit_ref_of(r) == "building4"
    # the split spelling folds everything; platform_ref_of keeps a piece's #k
    assert pad_base_ref("building38#1") == pad_base_ref(r.replace("4/b2", "38")) == "building38"
    assert platform_ref_of("building38#1") == "building38#1"


def test_strip_faces_pair_with_their_block_not_with_the_collars():
    from auto_patch_v2.constraints import GENERATORS, platform
    from auto_patch_v2.law import load_default
    from auto_patch_v2.model.planar import is_strip_ref
    law = load_default()
    F = lambda ref: types.SimpleNamespace(role="building", ref=ref)
    pm = types.SimpleNamespace(faces={
        0: F("t/b0"), 1: F("t/b0#strip"), 2: F("t/b1"), 3: F("t/b1#strip"),
        4: F("u"), 5: F("u#collar"), 6: F("t/landing0"), 7: F("t/landing0#collar")})
    assert platform.collar_faces(pm, law, is_strip_ref) == [
        ("t/b0", (1,), (0,)), ("t/b1", (3,), (2,))]
    assert platform.collar_faces(pm, law) == [
        ("t/landing0", (7,), (6,)), ("u", (5,), (4,))]
    names = [n for n, _g in GENERATORS]
    assert names.index("block_strip") == names.index("platform_collar") + 1


def _pad(ref, x0, x1, z):
    ring = ((0.0, x0), (0.0, x1), (1.0, x1), (1.0, x0))
    return types.SimpleNamespace(ref=ref, ring=ring, z=(z,) * 4)


def _part(pid, lat, lon, y=0.0):
    return types.SimpleNamespace(pid=pid, lat=lat, lon=lon, feet=((lat, lon, y),),
                                 box=(lat, lon, lat, lon), line=False)


def test_object_stage_cuts_the_contact_graph_at_the_block_boundary():
    import dataclasses

    from auto_patch_v2.airport import pad_block_seat as pbs

    @dataclasses.dataclass(frozen=True)
    class _Plan(ContactView):
        units: tuple
        contacts: tuple
        abutments: tuple = ()

    parts = (_part(0, 0.5, 0.1), _part(1, 0.5, 0.4), _part(2, 0.5, 0.6), _part(3, 0.5, 0.9))
    member = types.SimpleNamespace(parts=parts, resource="t.obj")
    plan = _Plan(units=(types.SimpleNamespace(members=(member,)),),
                 contacts=((0, 1), (1, 2), (2, 3)))
    pads = [_pad("t/b0", 0.0, 0.5, 10.0), _pad("t/b1", 0.5, 1.0, 12.0),
            _pad("other", 5.0, 6.0, 0.0)]
    cut, abu, counts = pbs.sever(plan, pads, ((1, 2),))
    assert cut.contacts == ((0, 1), (2, 3)) and abu == ()
    assert counts["block_contacts_cut"] == 1


def test_each_block_is_its_own_platform_with_a_declared_terrace_between():
    """§2 (5); spec §56 (3): the mint gives every block its own face
    ``<unit>/b<k>`` and leaves a STRIP (``#strip``) between two blocks'
    floors wide enough for the 1:3 bank of the predicted step — never one
    vertex at two floors, no collar — and registers each block as HELD."""
    from auto_patch_v2.law import Law
    from auto_patch_v2.model.registries import Registries
    from auto_patch_v2.planar.pad_blocks import Block, BlockPlan
    from auto_patch_v2.planar.platform import _mint_blocks

    law = Law.for_airport("HECA")
    bank = float(law.tables.emit.design.bank_slope)
    P = _dumbbell()
    chord = LineString([(230.0, 40.0), (230.0, 60.0)])
    left = Polygon([(0, 0), (200, 0), (200, 40), (230, 40), (230, 60), (200, 60),
                    (200, 100), (0, 100)])
    right = P.difference(left)
    plan = BlockPlan("t", "split", 0, 0,
                     [Block(0, 10, 100.0, polygon=left), Block(1, 10, 103.0, polygon=right)],
                     cuts=[chord], steps=[(0, 1, -3.0)])
    import dataclasses
    reg = dataclasses.make_dataclass("R", ["ref", "polygon"])("t", P)
    regs = Registries()
    PLATFORMS, HELD = regs.platforms, regs.held
    got = _mint_blocks(reg, P, plan, law, 10.0, 100, None, regs)
    assert got is not None
    plats, cols = got
    assert {r.ref for r in plats} == {"t/b0", "t/b1"}
    assert {r.ref for r in cols} == {"t/b0#strip", "t/b1#strip"}
    # nothing is eroded: the faces and the strips tile the unit exactly
    from shapely.ops import unary_union
    assert unary_union([r.polygon for r in plats + cols]).symmetric_difference(P).area < 1e-6
    assert [(p.ref, p.pad_m2) for p in PLATFORMS] == [
        ("t/b0", round(left.area, 1)), ("t/b1", round(right.area, 1))]
    assert set(HELD) == {"t/b0", "t/b1"} and HELD["t/b1"]["unit"] == "t"
    a = [r.polygon for r in plats if r.ref == "t/b0"]
    b = [r.polygon for r in plats if r.ref == "t/b1"]
    gap = min(p.distance(q) for p in a for q in b)
    assert gap >= 3.0 / bank - 1e-6            # the whole 1:3 bank fits


def test_no_cut_through_more_than_a_bay_of_building():
    """RULINGS 2026-09-30u (i): the neck is chosen narrowest-first, and a
    chord crossing more than a jetway bay of footed parts is no neck — a
    100 m-wide hall rising 3 m stays ONE block (its miss reported)."""
    P = box(0, 0, 400, 100).segmentize(20.0)
    C, S, z, per = _frontage(P, lambda x, y: 100.0 + (3.0 if x > 200.0 else 0.0))
    L, U = band(z, np.full(len(C), 0.2), S, per, A)
    pieces, cuts, _n, ok = bisect_blocks(P, C, L, U, z, margin=MARGIN, bay_m=BAY,
                                         max_blocks=5, neck=lambda s: s.length,
                                         seeds=300, dirs=8)
    assert not ok and len(pieces) == 1 and not cuts


def test_the_clearest_neck_wins_over_the_smaller_miss():
    """Two admissible cuts that both fix the miss: the one crossing no
    building (a 20 m courtyard gap in the neck measure) wins."""
    P = _dumbbell()
    C, S, z, per = _frontage(P, lambda x, y: 100.0 + (3.0 if x > 230.0 else 0.0))
    L, U = band(z, np.full(len(C), 0.5), S, per, A)
    hall = box(0, 0, 200, 100)          # footed parts: the left hall only
    pieces, cuts, necks, ok = bisect_blocks(
        P, C, L, U, z, margin=MARGIN, bay_m=BAY, max_blocks=5,
        neck=lambda s: s.intersection(hall).length, seeds=400, dirs=8)
    assert ok and len(cuts) == 1 and necks[0] == 0.0


# issue #126: a written group standing on two BLOCKS of one cut unit is
# seated where its WELDED parts stand, never by a lexical part-count tie
def _two_block_rows():
    # pid 25: the long sheet on b1; pid 26: a trinket on b0 (one rigid
    # group); 1-3 stand on b1, 4-5 on b0
    rows = {25: ("fu:0/b1",), 26: ("fu:0/b0",), 1: ("fu:0/b1",),
            2: ("fu:0/b1",), 3: ("fu:0/b1",), 4: ("fu:0/b0",),
            5: ("fu:0/b0",)}
    pads = [_pad("t/b0", 0.0, 0.5, 10.0), _pad("t/b1", 0.5, 1.0, 12.0)]
    return rows, pads


def test_a_group_on_two_blocks_joins_the_majority_of_its_welded_parts():
    from auto_patch_v2.airport import pad_block_seat as pbs
    rows, pads = _two_block_rows()
    welded = {25: {1, 2, 3, 26}, 26: {25}}
    # the part count ties 1:1 and the first id (b0) used to win
    counts: dict = {}
    assert pbs.seat_unit((25, 26), rows, None) == "fu:0/b0"
    assert pbs.seat_unit((25, 26), rows, welded, counts=counts) == "fu:0/b1"
    assert counts == {"block_groups_welded": 1}
    # a minority weld does not move it: 3 on b1 vs 1 on b0
    welded[26] = {25, 4}
    assert pbs.seat_unit((25, 26), rows, welded) == "fu:0/b1"


def test_a_welded_tie_is_a_reported_straddler_seated_by_its_feet():
    from auto_patch_v2.airport import pad_block_seat as pbs
    rows, pads = _two_block_rows()
    welded = {25: {1, 2}, 26: {4, 5}}
    feet_b0 = ((0.5, 0.2, 0.0), (0.5, 0.3, 0.0), (0.5, 0.7, 0.0))
    counts: dict = {}
    got = pbs.seat_unit((25, 26), rows, welded, feet_b0, pads, counts,
                        "sheet.obj")
    assert got == "fu:0/b0"
    assert counts[f"{pbs.STRADDLE_KEY}sheet.obj@fu:0"] == 1
    assert counts["block_groups_straddle"] == 1
    feet_b1 = ((0.5, 0.7, 0.0), (0.5, 0.8, 0.0))
    assert pbs.seat_unit((25, 26), rows, welded, feet_b1, pads) == "fu:0/b1"


def test_no_weld_means_the_feet_decide_and_nothing_is_reported():
    from auto_patch_v2.airport import pad_block_seat as pbs
    rows, pads = _two_block_rows()
    counts: dict = {}
    got = pbs.seat_unit((25, 26), rows, {7: {8}},
                        ((0.5, 0.8, 0.0),), pads, counts)
    assert got == "fu:0/b1" and counts == {}


def test_units_that_are_not_blocks_keep_the_part_count():
    from auto_patch_v2.airport import pad_block_seat as pbs
    rows = {1: ("fu:a",), 2: ("fu:b",), 3: ("fu:b",)}
    assert pbs.seat_unit((1, 2), rows, {1: {3}, 2: {3}}) == "fu:a"
    assert pbs.seat_unit((1, 2, 3), rows, {1: {9}}) == "fu:b"
    assert pbs.seat_unit((9,), rows, {}) is None


def test_the_file_split_follows_the_welded_block():
    from auto_patch_v2.airport import pad_block_seat as pbs  # noqa: F401
    from auto_patch_v2.airport.placement_plan import _split_by_unit
    rows, pads = _two_block_rows()
    P = type("P", (), {})

    def raw(*pids):
        ps = []
        for q in pids:
            p = P()
            p.pid = q
            ps.append(p)
        return (ps, "building", None, ())
    welded = {25: {1, 2, 3}}
    # raw 0 is the rigid {sheet, trinket} group, raw 1 stands on b0
    groups, n = _split_by_unit([[0, 1, 2]], [raw(25, 26), raw(4, 5), raw(1)],
                               rows, welded, pads)
    assert n == 1 and groups == [[0, 2], [1]]
    groups0, _ = _split_by_unit([[0, 1, 2]], [raw(25, 26), raw(4, 5), raw(1)],
                                rows)
    assert groups0 == [[0, 1], [2]]


def test_a_ringless_body_joins_the_block_its_welded_parts_stand_on():
    """``split_units``: a body standing on no block (C, north of both
    rings, its foot nearest b0) joins the block its WELDED parts stand on
    (B's, on b1); with no weld its feet decide, as 30u (iii) ruled."""
    import dataclasses

    from auto_patch_v2.airport import pad_block_seat as pbs
    from auto_patch_v2.airport.footprint_unit import PlanUnit

    @dataclasses.dataclass(frozen=True)
    class _Plan(ContactView):
        units: tuple
        contacts: tuple
        abutments: tuple = ()

    def member(res, *parts):
        return types.SimpleNamespace(resource=res, parts=parts)
    a = member("a.obj", _part(0, 0.5, 0.1), _part(1, 0.5, 0.3))
    b = member("b.obj", _part(2, 0.5, 0.7), _part(3, 0.5, 0.9))
    c = member("c.obj", _part(4, 1.5, 0.45))
    pads = [_pad("t/b0", 0.0, 0.5, 10.0), _pad("t/b1", 0.5, 1.0, 12.0)]
    un = PlanUnit(id="fu:0", bodies=((0, 0, 0), (0, 1, 0), (0, 2, 0)),
                  pids=frozenset(range(5)), members=("a.obj", "b.obj", "c.obj"),
                  boxes=(), area_m2=0.0)

    def seat(contacts):
        plan = _Plan(units=(types.SimpleNamespace(members=(a, b, c)),),
                     contacts=((0, 1), (2, 3)) + contacts)
        counts: dict = {}
        out = pbs.split_units([un], plan, pads, counts)
        return {u.id: u.bodies for u in out}, counts

    got, counts = seat(((4, 2), (4, 3)))
    assert got == {"fu:0/b0": ((0, 0, 0),),
                   "fu:0/b1": ((0, 1, 0), (0, 2, 0))}
    assert counts["block_bodies_welded"] == 1
    got, counts = seat(())
    assert got["fu:0/b0"] == ((0, 0, 0), (0, 2, 0))
    assert counts["block_bodies_nearest"] == 1
    got, counts = seat(((4, 1), (4, 2)))
    assert counts["block_bodies_straddle"] == 1
    assert counts[f"{pbs.STRADDLE_KEY}c.obj@fu:0"] == 1


def test_a_weld_into_a_third_block_counts_but_the_seat_stays_on_the_groups_own():
    """The majority is judged over EVERY block of the unit (SPJC's sheet:
    136 / 126 / 48 across b1 / b2 / b0 is a straddler), but the seat is a
    block the group stands on — its datum row is read from its own pids."""
    from auto_patch_v2.airport import pad_block_seat as pbs
    rows, pads = _two_block_rows()
    rows = {**rows, 7: ("fu:0/b2",), 8: ("fu:0/b2",), 9: ("fu:0/b2",)}
    counts: dict = {}
    welded = {25: {1, 2, 7, 8}, 26: {4}}
    assert pbs.seat_unit((25, 26), rows, welded, counts=counts,
                         name="sheet.obj") == "fu:0/b1"
    assert counts["block_groups_straddle"] == 1
    # a strict majority in a block the group has no part on is a straddler
    counts = {}
    welded = {25: {7, 8, 9}}
    assert pbs.seat_unit((25, 26), rows, welded, counts=counts,
                         name="sheet.obj") in ("fu:0/b0", "fu:0/b1")
    assert counts["block_groups_straddle"] == 1


# owner RULINGS 2026-10-02aj (2) "seat T3 as one level": the cut applies
# only where the unit's composed BASE is stepped (10-01f); a flat-based
# unit is ONE block at one datum, whatever its frontage reads
def _two_level_site(step_m: float, verdict: str):
    """A dumbbell unit (two 200 x 100 m halls, a 20 m neck) north of TWO
    aprons whose ground differs by ``step_m`` (west 100, east 100 +
    ``step_m``), a taxiway south of both and the runway beyond; the unit's
    cluster carries the composed base ``verdict``."""
    import dataclasses

    from shapely.affinity import translate

    from auto_patch_v2.law import Law
    from auto_patch_v2.planar.overlay import Region
    from test_v2frontage import _airport

    class _Dem:
        provenance = {"synthetic": "two levels"}

        def z(self, x, y):
            return 100.0 + (step_m if x > 230.0 else 0.0)

        def bounds(self):
            return (-5000.0, -5000.0, 5000.0, 5000.0)

    law = Law.for_airport("HECA")
    P = translate(_dumbbell(), 0.0, 200.0)
    regs = [Region("runway", "09/27", box(-800, -22.5, 800, 22.5), 3, "D", "airside", "cell"),
            Region("primary_parallel", "A", box(-100, 60, 560, 100), 3, "C", "airside", "cell"),
            Region("apron", "west", box(0, 100, 200, 200), None, None, "airside", "cell"),
            Region("apron", "east", box(260, 100, 460, 200), None, None, "airside", "cell")]
    airport = _airport(law, _Dem())
    to_ll = airport.frame.transformers()[1]
    ring = tuple(to_ll(x, y) for x, y in P.exterior.coords[:-1])
    cl = types.SimpleNamespace(id="unit:1#0/0", rings=(ring,),
                               base_profile={"verdict": verdict} if verdict else {})
    airport = dataclasses.replace(airport, clusters=(cl,))
    return P, regs, law, _Dem(), airport


def test_a_flat_based_unit_on_two_apron_levels_stays_one_block():
    from auto_patch_v2.planar.pad_blocks import plan_blocks, unit_base
    P, regs, law, dem, airport = _two_level_site(6.0, "flat")
    assert unit_base(P, airport) == ("flat", "unit:1#0/0")
    plan = plan_blocks("t3", P, regs, law, dem, airport, 2.0)
    assert plan is not None and plan.base == "flat"
    assert len(plan.blocks) == 1 and not plan.cuts and not plan.steps
    # no block cap was reached: the miss is the hold's residual
    assert plan.verdict == "residual"
    b = plan.blocks[0]
    # ONE datum, a level between the two aprons' grounds
    assert b.contact_min - 1e-6 <= b.datum <= b.contact_max + 1e-6


def test_a_flat_based_unit_takes_the_level_both_aprons_can_meet():
    """Two aprons 1 m apart, each within its reach of one level: the flat
    unit is one block, every contact HELD at that level (no residual)."""
    from auto_patch_v2.planar.pad_blocks import plan_blocks
    P, regs, law, dem, airport = _two_level_site(1.0, "flat")
    plan = plan_blocks("t3", P, regs, law, dem, airport, 2.0)
    assert plan.verdict == "one_block" and len(plan.blocks) == 1
    b = plan.blocks[0]
    assert b.residual == 0 and b.held == b.n_contacts
    assert 100.0 <= b.datum <= 101.0


def test_a_stepped_based_unit_is_one_pad_under_ruling_13():
    """Owner RULINGS 2026-11-09a (13) (#1935 EFHK): a connected group is ONE
    flat pad whatever its base; the 30r neck cut no longer runs (the law's
    ``frontage_blocks_max`` is 1) and the miss is the hold's residual, never
    a STOP."""
    from auto_patch_v2.planar.pad_blocks import plan_blocks
    P, regs, law, dem, airport = _two_level_site(6.0, "stepped")
    assert int(law.tables.structures.building_pad.frontage_blocks_max) == 1
    plan = plan_blocks("t3", P, regs, law, dem, airport, 2.0)
    assert plan.base == "stepped" and plan.verdict == "residual"
    assert len(plan.blocks) == 1 and not plan.cuts and not plan.steps


def test_no_base_read_is_one_pad_too():
    """FLAT / SLOPED / FEET and a unit with no base read (no base plane, no
    covering cluster) are all one block under (13)."""
    import dataclasses

    from auto_patch_v2.planar.pad_blocks import plan_blocks
    for v in ("sloped", "feet", ""):
        P, regs, law, dem, airport = _two_level_site(6.0, v)
        plan = plan_blocks("t3", P, regs, law, dem, airport, 2.0)
        assert len(plan.blocks) == 1, v
    plan = plan_blocks("t3", P, regs, law, dem,
                       dataclasses.replace(airport, clusters=()), 2.0)
    assert plan.base == "" and len(plan.blocks) == 1
