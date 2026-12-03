"""#2385 (LDSP 43.5366, 16.2990): a held split-level terminal is seated at
the airside floor the patch held it at on its block (``airport/
terminal_floor``), not at its walls' feet on the block's lower level."""
from __future__ import annotations

import types

from auto_patch_v2.airport import anchor_rule as AR
from auto_patch_v2.airport import terminal_floor as TF
from auto_patch_v2.airport.placement_read import pads_rims_from_graded_doc

FRONTAGES = [
    {"unit": "unit:5", "verdict": "held", "block": "building1", "air_y": 3.0},
    {"unit": "unit:8", "verdict": "unconfirmed", "block": "building16", "air_y": -14.0},
    {"unit": "unit:9", "verdict": "held", "block": None, "air_y": 0.0},
]


def _doc(floors):
    ring = [[0, 43.0, 16.0, 18.67], [1, 43.001, 16.0, 18.67], [2, 43.001, 16.001, 18.67]]
    faces = [{"id": 0, "role": "building", "ref": "building1", "ring": [0, 1, 2]},
             {"id": 1, "role": "building", "ref": "building2", "ring": [0, 1, 2]}]
    prov = {TF.KEY: floors} if floors else {}
    return {"vertices": ring, "faces": faces, "breaklines": [], "provenance": prov}


def test_only_held_records_on_a_block_are_published():
    assert TF.records(FRONTAGES) == [["building1", "unit:5", 3.0]]
    assert TF.records(()) == []


def test_the_pad_reader_carries_the_floor_on_its_block_only():
    pads, _rims = pads_rims_from_graded_doc(_doc(TF.records(FRONTAGES)))
    by = {p.ref: p for p in pads}
    assert by["building1"].floors == (("unit:5", 3.0),)
    assert by["building2"].floors == ()
    old, _ = pads_rims_from_graded_doc(_doc(None))
    assert all(p.floors == () for p in old)


def test_the_fold_keeps_the_floor():
    a = AR.PadRing("building1", ((0, 0), (0, 1), (1, 1)), (1.0, 1.0, 1.0), (),
                   (("unit:5", 3.0),))
    b = AR.PadRing("building1", ((0, 0), (0, 2), (2, 2), (2, 0)), (1.0,) * 4)
    assert AR.fold_pad_ref([a, b], "building1").floors == (("unit:5", 3.0),)


def test_a_unit_of_the_held_partition_unit_takes_its_floor():
    plan = types.SimpleNamespace(units=[types.SimpleNamespace(id=f"unit:{i}") for i in range(7)])
    pad = AR.PadRing("building1", (), (), (), (("unit:5", 3.0),))
    mine = types.SimpleNamespace(bodies=((5, 0, 0), (5, 3, 1)))
    other = types.SimpleNamespace(bodies=((2, 0, 0),))
    mixed = types.SimpleNamespace(bodies=((5, 0, 0), (2, 0, 0)))
    assert TF.floor_base(mine, plan, pad) == 3.0
    assert TF.floor_base(other, plan, pad) is None
    assert TF.floor_base(mixed, plan, pad) is None
    assert TF.floor_base(mine, plan, AR.PadRing("building1", (), ())) is None
