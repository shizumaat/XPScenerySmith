"""Twins of the underside slicer (spec one-seat-b2b C1/C2/C3, RULINGS
2026-12-04f/i/k): a two-floor unit gets one slice; a ramp, scattered
fragments and a routed group none; a raised floor reads the ground line."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from auto_patch_v2.airport.group_routing import _SeatPlan as SeatPlan
from auto_patch_v2.airport.underside_levels import _Contacts as Contacts
from auto_patch_v2.airport.underside_levels import flat_levels, ground_line
from auto_patch_v2.constraints.group_pads import _level
from auto_patch_v2.geom.underside_map import Layers
from auto_patch_v2.law import Law
from auto_patch_v2.model.registries import Registries
from auto_patch_v2.planar.low_slices import slice_pads
from auto_patch_v2.planar.overlay import Region
from shapely.geometry import box

W, H = 80, 60


@pytest.fixture(scope="module")
def law():
    return Law.load()


def _airport(tread: np.ndarray) -> SimpleNamespace:
    """One unit over the 80 x 60 m pad at the origin, its tread ``tread``."""
    nan = np.full(tread.shape, np.nan)
    layers = Layers(0.0, 0.0, 1.0, np.zeros(tread.shape), nan, nan, nan, tread)
    m = SimpleNamespace(unit="u1", plan=np.isfinite(tread), layers=layers)
    return SimpleNamespace(undersides={("k",): m}, clusters=[SimpleNamespace(id="u1", pids=(1,))])


def _pad() -> list:
    return [Region("building", "building7", box(0, 0, W, H), None, None, "groundside", "cell")]


def _seat(skip=frozenset()) -> SeatPlan:
    return SeatPlan({1: 5}, frozenset(skip), {}, frozenset(), frozenset())


def _run(tread, law, skip=frozenset()):
    reg = Registries()
    counts: dict = {}
    out = slice_pads(_pad(), [], _airport(tread), law, 0.5, counts, reg=reg, seat=_seat(skip))
    return out, reg, counts


def _grid():
    jj, ii = np.meshgrid(np.arange(W), np.arange(H))
    return jj + 0.5, ii + 0.5


def test_a_two_floor_unit_gets_one_slice(law):
    e, _n = _grid()
    out, reg, counts = _run(np.where(e > 50.0, -4.0, 0.0), law)
    lows = {k: v for k, v in reg.landings.items() if v.get("source") == "underside"}
    assert list(lows) == ["building7/p1"]
    rec = lows["building7/p1"]
    assert rec["kind"] == "low_level" and rec["gid"] == 5 and rec["y_lo"] == -4.0
    refs = {r.ref for r in out}
    assert {"building7", "building7/p1", "building7/p1#strip"} <= refs
    assert "building7/p1" in counts["low_level_underside_list"]


def test_a_ramp_gets_none(law):
    e, _n = _grid()
    _out, reg, _c = _run(-0.08 * e, law)
    assert not reg.landings


def test_scattered_fragments_get_none(law):
    e, n = _grid()
    t = np.zeros(e.shape)
    for x0, y0 in ((10, 10), (30, 40), (60, 15)):          # 4 x 5 = 20 m2 each
        t[(e > x0) & (e < x0 + 4) & (n > y0) & (n < y0 + 5)] = -3.0
    _out, reg, _c = _run(t, law)
    assert not reg.landings


def test_a_routed_group_gets_none(law):
    e, _n = _grid()
    _out, reg, _c = _run(np.where(e > 50.0, -4.0, 0.0), law, skip={5})
    assert not reg.landings


def test_a_raised_floor_reads_the_ground_line(law):
    """12-04i: a floor 0.6 m over the object's zero puts the pad at z0 + 0."""
    assert ground_line(0.6, 3.0) == 0.0 and ground_line(-0.6, 3.0) == -0.6
    assert ground_line(3.5, 3.0) == 3.5
    yk, ev = _level(np.full(80, 0.6), 3.0)
    assert yk == 0.0 and ev == 80                 # evidence counted at the floor read


def test_small_and_sloped_pieces_join_the_lower_level():
    e, n = (a.ravel() for a in _grid())
    h = np.where(e > 50.0, -4.0, 0.0)
    h[(e > 45.0) & (e <= 50.0)] = -2.0 - 0.1 * (e[(e > 45.0) & (e <= 50.0)] - 45.0)
    c = Contacts(e, n, h, np.ones(len(e), bool), np.ones(len(e)))
    lv = flat_levels(c, slope_max=0.01, split_m=0.5)
    assert [round(x.y, 2) for x in lv] == [-4.0, 0.0]
    assert lv[0].area_m2 > 29 * 60                # the ramp joined the -4 level
