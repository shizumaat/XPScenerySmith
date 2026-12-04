"""THE ONE GROUP SEAT between the stages (``constraints/group_seat``; owner
RULINGS 2026-12-04a/b/c/d, spec one-seat-mechanism-20261204 B1)."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
from auto_patch_v2.constraints import group_seat as gs
from auto_patch_v2.law import Law
from auto_patch_v2.model.constraints import ConstraintSet, Diff, Linear, Pin, Source

SRC = Source("t", "t")


def test_pad_key_keeps_surplus_pieces_and_drops_risers():
    assert gs._pad_key("building1") == "building1"
    assert gs._pad_key("building1#2") == "building1"
    assert gs._pad_key("building1/p1") == "building1/p1"
    assert gs._pad_key("building1/p1#strip") is None
    assert gs._pad_key("building1#collar") is None


def test_levels_join_zeros_within_level_dz():
    lab = gs._levels(np.array([10.0, 10.2, 13.0, 10.1, 13.1]))
    assert lab[0] == lab[1] == lab[3] != lab[2] == lab[4]


def test_largest_contact_seats_the_group_and_others_are_reported():
    # level A: 3 stations reading z - y = 10; level B: 2 stations reading 12
    e = np.array([0.0, 1.0, 2.0, 40.0, 41.0])
    n = np.zeros(5)
    h = np.array([1.0, 1.0, 1.0, 0.0, 0.0])
    zs = {0.0: 11.0, 1.0: 11.0, 2.0: 11.0, 40.0: 12.0, 41.0: 12.0}
    got = gs._contact_seat(e, n, h, np.ones(5, bool), e, n,
                           lambda x, _y: zs[float(x)])
    assert got == (10.0, 3, [(2, 12.0)])
    assert gs._contact_seat(e, n, h, np.zeros(5, bool), e, n, lambda x, y: 0.0) is None


def test_held_pad_seats_first():
    surf = SimpleNamespace()
    got = gs._seat_of(surf, [], [], [(18.7, 84), (15.0, 9)])
    assert got == (18.7, "held", [(9, 15.0)], 84)


class _PM:
    """A planar map stub: faces whose rings are vertex lists."""

    def __init__(self, faces):
        self.faces = {k: SimpleNamespace(ring=tuple(v), holes=(), role=role, ref=f"r{k}")
                      for k, (role, v) in faces.items()}

        self.registries = SimpleNamespace(landing_runouts={})

    def ring_vertices(self, cycle):
        return tuple(cycle)


def test_pins_are_hard_and_dead_rows_leave():
    pm = _PM({7: ("building", [1, 2, 3, 4]), 8: ("apron", [4, 5])})
    seat = gs.GroupSeat(5, 100.0, "ground", (1, 2), ((7, "building9", -2.0),))
    cs = ConstraintSet(
        pins=(Pin(3, 50.0, SRC),),                          # a hard pin is kept
        diffs=(Diff(2, 9, 0.05, 5.0, SRC),),                # reaches ground: live
        linears=(Linear(((1, 1.0), (8, -1.0)), None, 0.0, SRC),))   # 8 a constant: dead
    out, rep = gs.pin_pads(pm, Law.load(), [seat], cs, levels={8: 97.0, 4: 98.0, 5: 98.0})
    # 3 is a hard pin's, 4 an apron's: neither is pinned
    assert rep == {"pinned": 2, "rigid": 0, "riser_vertices": 0, "dead_rows": 1,
                   "constant_off": 0, "unpinned": {"apron": 0, "plateau": 0, "structure": 0,
                                "runout": 0},
                   "datums": {}, "back": {}}
    assert [(d.a, d.b) for d in out.diffs] == [(2, 9)]
    pins = {r.terms[0][0]: r.hi for r in out.linears if r.terms[0][1] > 0}
    assert pins == {1: 98.0, 2: 98.0}
    assert all(r.source.ruling.split(" (")[0] == "structures.building_pad platform plane"
               for r in out.linears)


def test_a_vertex_two_levels_ask_for_is_a_riser():
    pm = _PM({1: ("building", [1, 2, 3]), 2: ("building", [3, 4, 5])})
    seat = gs.GroupSeat(5, 10.0, "ground", (), ((1, "a", 0.0), (2, "b", -3.0)))
    _cs, rep = gs.pin_pads(pm, Law.load(), [seat], ConstraintSet(), levels={})
    assert rep["pinned"] == 4 and rep["riser_vertices"] == 1


def test_published_names_the_groups_parts():
    view = SimpleNamespace(group_of=lambda: {10: 1, 11: 1, 12: -1, 13: 2})
    airport = SimpleNamespace(partition=SimpleNamespace(footprint=view, connectors=None))
    recs = gs.published([{"gid": 1, "z0": 5.0, "source": "ground"}], airport,
                        law=SimpleNamespace())
    assert recs == ({"gid": 1, "z0": 5.0, "source": "ground", "pids": [10, 11]},)
    assert gs.published((), airport, law=None) == ()


def test_a_storey_level_keeps_its_storey_y():
    pm = SimpleNamespace(registries=SimpleNamespace(landings={
        "b1/p1": {"block": "b1", "y": 4.1, "kind": "upper_level"},
        "b2/p1": {"block": "b2", "y_feet": -3.0, "kind": "low_level"},
        "b3/p1": {"block": "bX", "y": -5.0, "kind": "low_level"}}))
    got = gs._landing_levels(pm, {1: [(1, "b1", 0.2, 50), (2, "b1/p1", 0.0, 9),
                                     (3, "b2/p1", 0.0, 9), (4, "b3/p1", 0.0, 9)]})
    assert got == {1: [(1, "b1", 0.2, 50), (2, "b1/p1", 4.3, 9), (3, "b2/p1", -3.0, 9)]}


def test_a_groundside_seat_is_rigid_and_stage_two_places_it():
    pm = _PM({1: ("building", [1, 2]), 2: ("building", [3, 4])})
    seat = gs.GroupSeat(6, 10.0, "groundside", (), ((1, "a", 0.0), (2, "b", -3.0)))
    out, rep = gs.pin_pads(pm, Law.load(), [seat], ConstraintSet(), levels={})
    assert rep["pinned"] == 0 and rep["rigid"] == 4 and rep["datums"] == {6: (1, 0.0)}
    ties = {(r.terms, r.hi) for r in out.linears}
    assert (((3, 1.0), (1, -1.0)), -3.0) in ties and (((2, 1.0), (1, -1.0)), 0.0) in ties
    view = SimpleNamespace(group_of=lambda: {10: 6})
    airport = SimpleNamespace(partition=SimpleNamespace(footprint=view, connectors=None))
    surf = SimpleNamespace(vertices=(SimpleNamespace(id=1, z=42.5),))
    got = gs.published([{"gid": 6, "z0": 10.0, "source": "groundside", "datum": [1, 0.0]}],
                       airport, None, surf)
    assert got == ({"gid": 6, "z0": 42.5, "source": "groundside", "pids": [10]},)


def test_a_pad_the_apron_holds_off_its_level_is_left_unpinned():
    pm = _PM({1: ("building", [1, 2, 3]), 2: ("building", [4, 5, 6]), 3: ("apron", [6, 7])})
    seat = gs.GroupSeat(5, 10.0, "airside", (), ((1, "a", 0.0), (2, "b", 0.0)))
    # face 1's vertex 3 is an apron constant 0.3 m off the seat: apron-held
    _cs, rep = gs.pin_pads(pm, Law.load(), [seat], ConstraintSet(),
                           levels={3: 10.3, 6: 10.0, 7: 10.0})
    assert rep["back"] == {5: [(1, "apron")]} and rep["pinned"] == 2
    # face 2 welds a stage-2 apron vertex (7 is no constant): a plateau
    cs = ConstraintSet(diffs=(Diff(5, 7, 0.0, 0.0, SRC),))
    _cs, rep = gs.pin_pads(pm, Law.load(), [seat], cs, levels={3: 10.0, 6: 10.0})
    assert rep["back"] == {5: [(2, "plateau")]} and rep["pinned"] == 2


def test_a_pad_welding_a_structure_is_left_to_it():
    pm = _PM({1: ("building", [1, 2, 3]), 2: ("tunnel_ramp", [3, 4])})
    seat = gs.GroupSeat(5, 10.0, "ground", (), ((1, "a", 0.0),))
    _cs, rep = gs.pin_pads(pm, Law.load(), [seat], ConstraintSet(), levels={})
    assert rep["back"] == {5: [(1, "structure")]} and rep["pinned"] == 0


def test_a_landing_a_road_runs_out_to_is_left_to_the_landing_code():
    pm = _PM({1: ("building", [1, 2, 3])})
    pm.registries = SimpleNamespace(landing_runouts={"r#run": {"landing": "b/landing1"}})
    seat = gs.GroupSeat(5, 10.0, "held", (), ((1, "b/landing1", 0.0),))
    _cs, rep = gs.pin_pads(pm, Law.load(), [seat], ConstraintSet(), levels={})
    assert rep["back"] == {5: [(1, "runout")]} and rep["pinned"] == 0
