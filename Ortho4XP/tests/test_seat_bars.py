"""Twin of tools/seat_bars.py: the slice list and the PAD READ line parse."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _mod():
    spec = importlib.util.spec_from_file_location("seat_bars_twin", ROOT / "tools" / "seat_bars.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_the_slices_are_read_off_the_pad_read_line():
    sb = _mod()
    log = ("[X] PAD READ arrangement {'pads': 3, 'low_level_underside_list': "
           "'b5/p1 on b5 g12 y -0.99 (y_lo -0.99) 16800 m2; b7/b0/p2 on b7/b0 g3 y -8.00 "
           "(y_lo -8.10) 550.5 m2', "
           "'low_level_underside_overlaps': 'b9 y -2.89 353 m2 on b9/p1'}\n")
    got = sb._slices({"log": log})
    assert [(s["ref"], s["block"], s["gid"], s["y_lo"]) for s in got] == [
        ("b5/p1", "b5", 12, -0.99), ("b7/b0/p2", "b7/b0", 3, -8.10)]
    assert sb._pad_read(log)["low_level_underside_overlaps"].startswith("b9 y -2.89")
    assert sb._stage1("stage 1 AIRSIDE 715 unknowns / 2428 rows, 0/20290 hard violated") == {
        "unknowns": 715, "rows": 2428, "hard_violated": 0, "hard": 20290}
