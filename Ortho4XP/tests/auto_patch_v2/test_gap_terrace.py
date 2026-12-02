"""Twins of the terrace inside a gap piece (spec §55 (2)-(3), step S1; owner
RULINGS 2026-10-04u, 2026-10-06d): the step cut, the knife, the lot cut, the
floors, and determinism — on synthetic pieces."""
from __future__ import annotations

import pathlib
import pickle
import random

import pytest

from shapely.geometry import box

from auto_patch_v2.classify import gap_terrace as gt
from auto_patch_v2.classify.rules import load_rules
from auto_patch_v2.law import Law

LAW, RULES = Law.for_airport("HECA"), load_rules()
CAP = 0.08
FLOOR = float(LAW.tables.emit.terrace.pad_terrace_floor_m)
FRAMES = pathlib.Path("/Users/noah/XPTerrainBuilderData/.harness/frames/gaps3")


def _run(x0, x1, y, z, cls, n=9, cap=CAP, knife=0.0):
    return [gt.Station((x0 + (x1 - x0) * k / (n - 1), y), z, cls, cap, knife, f"{cls}:r")
            for k in range(n)]


def _canon(cut):
    return sorted((p.suffix, p.kind, p.group, round(p.poly.area, 3),
                   tuple(round(v, 2) for v in p.poly.bounds)) for p in cut.parts)


def test_two_stations_the_cap_cannot_join_cut_the_piece_in_two_with_one_knife():
    piece = box(0, 0, 60, 40)
    st = [gt.Station((27.0, -1.5), 90.0, "pad", CAP, 0.0, "building:a"),
          gt.Station((33.0, -1.5), 95.0, "lot", CAP, 0.0, "parking_lot:b")]
    assert not gt.consistent(*st, CAP, FLOOR)          # 5 m over 6 m
    cut = gt.terrace_cut(piece, st, LAW, RULES, cap=CAP)
    assert len(cut.groups) == 2 and cut.knives == 1 and not cut.merged
    a, b = cut.parts
    assert {a.kind, b.kind} == {"step"} and {a.suffix, b.suffix} == {"/s0", "/s1"}
    assert a.group != b.group
    k = gt.knife_m(LAW)
    assert k <= a.poly.distance(b.poly) <= k + 4 * RULES.cells.snap_grid_m
    # half from each side of the midline x = 30
    assert abs(a.poly.area - b.poly.area) < 1.0
    assert abs((a.poly.area + b.poly.area) - (60 * 40 - a.poly.distance(b.poly) * 40)) < 1.0


def test_two_stations_under_the_floor_weld_and_the_piece_is_not_cut():
    # (i') 0.9 m over 6 m is 15 %: over the cap, under the terrace floor
    piece = box(0, 0, 60, 40)
    st = [gt.Station((27.0, -1.5), 90.0, "pad", CAP, 0.0, "building:a"),
          gt.Station((33.0, -1.5), 90.9, "lot", CAP, 0.0, "parking_lot:b")]
    assert gt.consistent(*st, CAP, FLOOR) and not gt.consistent(*st, CAP, 0.0)
    cut = gt.terrace_cut(piece, st, LAW, RULES, cap=CAP)
    assert len(cut.groups) == 1 and cut.knives == 0 and not cut.merged
    assert [(p.suffix, p.kind) for p in cut.parts] == [("", None)]


def test_a_ramp_short_by_less_than_the_floor_reaches_the_road_with_no_knife():
    # (ii') the owner's pair: 7.14 m over 87.7 m needs 89 m at the cap —
    # 0.12 m short, under the floor: ONE group, and on that line no lot
    piece = box(0, 0, 80, 86.2)
    st = _run(0, 80, 87.7, 99.7, "road") + _run(0, 80, 0.0, 92.56, "apron")
    assert not gt.consistent(st[0], st[9], CAP, 0.0)
    cut = gt.terrace_cut(piece, st, LAW, RULES, cap=CAP)
    assert len(cut.groups) == 1 and cut.knives == 0
    assert all(p.kind != "lot" for p in cut.parts)      # the ramp reaches the road
    assert abs(sum(p.poly.area for p in cut.parts) - piece.area) < 1e-3


def test_a_road_and_an_apron_at_two_levels_make_a_lot_and_a_ramp_on_one_breakline():
    piece = box(0, 0, 80, 100)
    st = _run(0, 80, 101.5, 97.0, "road") + _run(0, 80, 0.0, 92.0, "apron")
    cut = gt.terrace_cut(piece, st, LAW, RULES, cap=CAP)
    assert len(cut.groups) == 1 and cut.knives == 0     # the cap joins them: no step
    kinds = {p.kind: p for p in cut.parts}
    assert set(kinds) == {"lot", "ramp"}
    lot, ramp = kinds["lot"], kinds["ramp"]
    assert (lot.suffix, ramp.suffix) == ("/lot", "/ramp0")
    step = LAW.tables.emit.terrace.gap_cut_sample_m
    depth = ramp.poly.bounds[3] - ramp.poly.bounds[1]
    assert abs(depth - 5.0 / CAP) <= step               # 62.5 m, to a sample
    shared = lot.poly.boundary.intersection(ramp.poly.boundary)
    assert shared.length >= 80.0 - 1e-6                 # ONE breakline, shared
    assert abs(lot.poly.area + ramp.poly.area - piece.area) < 1e-3
    assert lot.poly.distance(box(0, 100, 80, 101)) == 0.0   # the lot is the road's side


def test_neighbours_at_one_level_do_not_cut_the_piece():
    piece = box(0, 0, 80, 100)
    st = _run(0, 80, 101.5, 92.5, "road") + _run(0, 80, 0.0, 92.0, "apron")
    cut = gt.terrace_cut(piece, st, LAW, RULES, cap=CAP)
    assert [(p.suffix, p.kind) for p in cut.parts] == [("", None)]
    assert cut.parts[0].poly.equals(piece)


def test_a_piece_too_small_for_a_lot_is_one_ramp():
    # 5 m of fall needs 62.5 m of ramp; the piece is 64 m deep: 1.5 m of lot
    piece = box(0, 0, 80, 64)
    st = _run(0, 80, 65.5, 97.0, "road") + _run(0, 80, 0.0, 92.0, "apron")
    cut = gt.terrace_cut(piece, st, LAW, RULES, cap=CAP)
    assert [(p.suffix, p.kind) for p in cut.parts] == [("", None)]


def test_a_piece_beside_roads_only_is_one_lot():
    piece = box(0, 0, 80, 40)
    cut = gt.terrace_cut(piece, _run(0, 80, 41.5, 97.0, "road"), LAW, RULES, cap=CAP)
    assert [(p.suffix, p.kind) for p in cut.parts] == [("/lot", "lot")]


def test_a_sliver_between_two_levels_is_merged_and_its_station_reported():
    piece = box(0, 0, 60, 40)
    st = _run(0, 60, -1.5, 90.0, "apron", n=11) \
        + [gt.Station((30.0, 41.5), 99.0, "pad", CAP, 0.0, "building:c")]
    cut = gt.terrace_cut(piece, st, LAW, RULES, cap=CAP)
    assert len(cut.groups) == 2
    # the pad's Voronoi cell is the far half of the piece: it stands
    assert cut.knives == 1 and len(cut.parts) == 2
    tiny = [gt.Station((30.0, 6.0), 99.0, "pad", CAP, 0.0, "building:c")]
    cut2 = gt.terrace_cut(box(0, 0, 60, 5), _run(0, 60, -1.5, 90.0, "apron", n=31) + tiny,
                          LAW, RULES, cap=CAP)
    assert cut2.knives == 0 and len(cut2.parts) == 1
    assert [m["ring"] for m in cut2.merged] == ["building:c"]


def test_the_knife_satisfies_the_three_laws_it_stands_between():
    k = gt.knife_m(LAW)
    em = LAW.tables.emit
    assert k >= em.terrace.separation_m                 # two SHAPES
    assert k >= em.identity.min_distinct_spacing_m      # two NODES at emit
    assert k < em.instrument.step_contact_tol_m         # a DECLARED gap joint


def test_the_cut_does_not_depend_on_the_order_of_its_stations():
    piece = box(0, 0, 120, 100)
    st = (_run(0, 120, 101.5, 97.0, "road") + _run(0, 60, 0.0, 92.0, "apron")
          + [gt.Station((110.0, -1.5), 84.0, "pad", CAP, 0.95, "building:d"),
             gt.Station((121.5, 20.0), 91.0, "lot", CAP, 0.0, "parking_lot:e")])
    want = _canon(gt.terrace_cut(piece, st, LAW, RULES, cap=CAP))
    assert len(want) > 1
    rnd = random.Random(7)
    for _ in range(4):
        sh = list(st)
        rnd.shuffle(sh)
        assert _canon(gt.terrace_cut(piece, sh, LAW, RULES, cap=CAP)) == want


def test_part_kind_reads_the_last_segment_of_the_ref():
    from auto_patch_v2.model.planar import gap_part_kind, is_gap_ref
    want = {"gap:7": None, "gap:7/lot": "lot", "gap:7/lot1": "lot",
            "gap:7/ramp0": "ramp", "gap:0/s4": "step", "gap:0/s4/lot": "lot",
            "gap:0/s12/ramp3": "ramp", "gap:0/s4/lot#2": "lot", "pav7/lot": None}
    assert {r: gap_part_kind(r) for r in want} == want
    assert all(is_gap_ref(r) for r in want if r.startswith("gap:"))


@pytest.mark.skipif(not (FRAMES / "HECA.pkl").exists()
                    or not (FRAMES / "BASE" / "solved.pkl").exists(),
                    reason="frames gaps3 (capture + solved base) not mounted")
def test_the_rule_read_on_a_real_map_gives_the_recorded_counts():
    """(vii) THE FRAME TWIN (spec §55 (7), (13)): the rule's reading of one
    recorded map — a change in these counts is a change in the rule."""
    import dataclasses as dc

    from auto_patch_v2.airport import frame_entry as fe
    from auto_patch_v2.airport.obj8 import ResourceCache
    from auto_patch_v2.classify import classify
    from auto_patch_v2.pipeline.late_stage import cut_classification
    from auto_patch_v2.planar.cluster import clusters
    from shapely.geometry import Point, Polygon
    with open(FRAMES / "HECA.pkl", "rb") as fh:
        airport = pickle.load(fh)["airport"]
    law = Law.for_airport(airport.icao)
    airport = dc.replace(airport, clusters=clusters(airport, law))
    cache = ResourceCache(law.tables.structures.basin.min_solid_thickness_m, fe.quantum(law))
    cl = classify(airport, law, RULES, cache=cache)
    with open(FRAMES / "BASE" / "solved.pkl", "rb") as fh:
        base = pickle.load(fh)
    cl2, rep = cut_classification(cl, base["pm"], base["z"], law, RULES)
    dropped = sum(p["knife_dropped_m2"] for p in rep["pieces"])
    # RE-RECORDED (lane walls3, RULINGS 2026-10-07d): the pair test is the
    # piece's cap + the terrace floor, and the road / ramp cap rose 8 -> 10 %,
    # so fewer pairs cut — (93, 48, 66, 6) at 8 %.
    # RE-RECORDED (lane gapapron4, spec §59 / RULINGS 2026-10-08g): the 11
    # apron-classed pieces of this capture are stage-1 cells and are not cut
    # — (84, 34, 66, 9) with them in the last stage.
    # RE-RECORDED (lane seat2, spec §62 (3) R-D rule 1): a PAD ring's stations
    # are read at the pad's own reach (the piece's stand-off + its noding
    # margin), so 7 more pad stations stand beside parts of another group —
    # (69, 34, 49, 9) at the plain reach.
    # RE-RECORDED (lane slab229, issue #229 / RULINGS 2026-10-10o (B)): the
    # base-slab pieces of this capture (groundside pieces of their own, the
    # pack's pieces unchanged) are cut too — (69, 34, 56, 9) without them.
    # RE-RECORDED (lane drape229, owner RULINGS 2026-10-14d): the level
    # plates touching no wall are slabs on the drape side, the kerb ring
    # `T23/door` comp 9 is not — the eight new slab pieces each stay ONE
    # part (no knife, no merged station) — (79, 34, 56, 9) before.
    # RE-RECORDED (lane regL3, RULINGS 2026-10-15l (1), audit row 3): the
    # taxiway strip is measured from the CENTRELINE, so the band envelope a
    # gap piece may not claim narrows and the pack's pieces go 38 -> 42
    # (``test_gap_apron``) — (90, 34, 56, 9) before.
    # RE-RECORDED (lane m15, issue #798, owner RULINGS 2026-10-19w): the
    # slope pads take ground from the gap pieces round them (gap:0's main
    # lot 571,967 -> 569,933 m2, gap:2 53,392 -> 50,617 m2, gap:5/s0
    # 15,660 -> 14,756 m2), so two parts more — gap:0/s0 leaves a third lot
    # part (gap:0/s0/lot2, 345 m2) and the 361 m2 sliver beside the apron at
    # 30.1250, 31.4061 is a piece of its own (gap:36, the later refs moving
    # up by one) — (92, 34, 60, 9) before.
    # RE-RECORDED (#1876, owner sim read on #1877): ``dsf:objpav115`` is a
    # service road, so the 399 m2 apron gap piece beside it (30.1268, 31.4092)
    # is a groundside piece (gap:37, 273 m2) cut as one part more —
    # (94, 34, 60, 9) before.
    # RE-RECORDED (#1900, owner RULINGS 2026-11-10l): ``dsf:objpav99``'s neck
    # beside route18 is a service road, so a new groundside piece stands
    # beside it (gap:19, 1,035 m2 at 30.1266, 31.4092) — every other piece
    # is unchanged.  It is cut once and merges 11 stations into its main
    # group: read against this frame's BASE solve, which still carries the
    # taxi E zone1 strip the neck used to mint (184.6 m2 knife-dropped) —
    # (95, 34, 60, 9) before.
    # RE-RECORDED (owner RULINGS 2026-11-10m): the narrow strips along taxi E
    # join it as its shoulders, and the road gap piece beside them at
    # 30.1273, 31.4108 shrinks 1,253 -> 975 m2 — one part and three merged
    # stations fewer; knives and the knife-dropped area unchanged —
    # (96, 35, 71, 194) before.
    # RE-RECORDED (batch 18, #2068 13aa (2)): five footless plates are base
    # slabs, five more parts — 95 -> 100
    # RE-RECORDED (test-556, #2134 apron reclass): l2134's apron gate
    # re-roles pieces of this HECA capture, so the gap pieces and their cut
    # change; attributed by reading this twin on the merged tree with
    # l2134's src diff reverted, which gives the old counts back —
    # (100, 35, 68, 194) before.
    # RE-RECORDED (lane lapron3, owner RULINGS 2026-12-02b: apron is decided
    # by aircraft access): gapapron:0 / 1 / 3 / 8 beside the partly reached
    # §27 faces touch no apron and are road pieces (``test_gap_apron``'s
    # 12-02b re-record), so they are cut as groundside lots -- nine parts
    # and 29 merged stations more; knives and the knife-dropped area
    # unchanged.  Attributed by this twin with ``_by_access``'s radius set
    # to 0 (the pre-12-02b whole flip), which gives the old counts back --
    # (105, 34, 66, 9) before.
    assert (rep["parts"], rep["knives"], rep["merged"], int(dropped)) == (114, 34, 95, 9)
    to_xy = airport.frame.transformers()[0]
    # (the second site read gap:7/ramp0 at the 8 % cap: under 10 % the lot
    # reaches it and no ramp part is cut there)
    sites = {(30.1154841, 31.4105884): "gap:7/lot", (30.1159784, 31.4106264): "gap:7/lot",
             (30.1193169, 31.4085087): "gap:0/s4/lot"}
    for (lat, lon), ref in sites.items():
        pt = Point(*to_xy(lon, lat))
        hit = [c.ref for c in cl2.cells if str(c.ref).startswith("gap:")
               and Polygon(c.ring, c.holes).contains(pt)]
        assert hit == [ref]


def test_a_gap_part_bears_a_shape_by_kind_and_a_plain_groundside_face_does_not():
    """Spec §55 (13): the shapes reader admits a face by role OR by
    ``is_gap_ref`` — no standing groundside face changes."""
    import types

    from auto_patch_v2.model.planar import bears_shape
    roles = set(LAW.tables.emit.terrace.shape_roles)
    assert "groundside_pavement" not in roles
    face = lambda ref, role="groundside_pavement": types.SimpleNamespace(ref=ref, role=role)
    assert bears_shape(face("gap:7/s0"), roles) and bears_shape(face("gap:3"), roles)
    assert not bears_shape(face("dsf:pol10"), roles)
    assert bears_shape(face("pav37", "apron"), roles)
