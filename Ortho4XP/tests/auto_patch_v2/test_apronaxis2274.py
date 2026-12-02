"""Owner RULINGS 2026-12-01h (1) (#2274): AN APRON BESIDE A YIELDED CODE-1
RUNWAY ON CREDIBLE LIDAR IS PRICED ON THAT RUNWAY'S AXES
(``constraints/apron_axis``): along the runway by its yielded grade, across
it by its transverse limit; one reader for the generator, v2 verify and the
census."""
from __future__ import annotations

import math
import sys
import types
from pathlib import Path

import pytest

from auto_patch_v2.constraints import apron as AP
from auto_patch_v2.constraints.apron_axis import axis_cap, runway_axes
from auto_patch_v2.constraints.runway_yield import TaxiYield
from auto_patch_v2.law import Law
from auto_patch_v2.model.constraints import Source
from auto_patch_v2.pipeline.publication import TAXI_YIELD_AXIS_TAG

ROOT = Path(__file__).resolve().parents[2]
LAW = Law.for_airport("KXYZ")
AXIS = (1.0, 0.0, 0.02, 0.1)            # the runway runs east; 2 % across; 10 % ceiling


def test_along_the_runway_the_pair_keeps_the_yielded_cap():
    assert axis_cap(0.027, AXIS, 100.0, 0.0) == pytest.approx(0.027)


def test_across_the_runway_the_pair_takes_the_transverse_limit_on_top():
    # 40 m along and 30 m across: 0.027 * 40 + 0.02 * 30 = 1.68 m over 50 m
    assert axis_cap(0.027, AXIS, 40.0, -30.0) == pytest.approx(1.68 / 50.0)
    assert axis_cap(0.027, AXIS, 0.0, 30.0) == pytest.approx(0.027)   # a lift only


def test_the_lift_never_passes_the_pavement_ceiling():
    assert axis_cap(0.09, (1.0, 0.0, 0.09, 0.1), 10.0, 10.0) == pytest.approx(0.1)


def _rc(code=1, yielded=True, junctions=()):
    return types.SimpleNamespace(code_number=code, code_letter="A", yielded=yielded,
                                 junctions=junctions)


def _airport(klass="lidar"):
    end = lambda x, y: types.SimpleNamespace(xy=(x, y))           # noqa: E731
    return types.SimpleNamespace(
        runways=[types.SimpleNamespace(id="10/28", ends=(end(0.0, 0.0), end(600.0, 0.0)))],
        flat_site=types.SimpleNamespace(signals={"s2_source_class": klass}))


def test_the_gate_is_a_yielded_code_1_runway_on_credible_lidar():
    got = runway_axes({"10/28": _rc()}, LAW, _airport())
    ux, uy, cross, ceiling = got["10/28"]
    assert (ux, uy) == pytest.approx((1.0, 0.0))
    assert cross == pytest.approx(0.02) and ceiling > cross
    assert runway_axes({"10/28": _rc(code=3)}, LAW, _airport()) == {}
    assert runway_axes({"10/28": _rc(yielded=False)}, LAW, _airport()) == {}
    assert runway_axes({"10/28": _rc(junctions=("j",))}, LAW, _airport()) == {}
    assert runway_axes({"10/28": _rc()}, LAW, _airport("fine")) == {}


def test_the_apron_tier_mints_its_hard_pairs_on_the_axes():
    xy = {1: (0.0, 0.0), 2: (40.0, 30.0), 3: (100.0, 0.0)}
    src = Source("apron", "t", ())
    tier = AP._Tier(7, "pav1", 0.027, 0.01, lift={}, axis=AXIS, xy=xy)
    hard = [r for r in tier.rows(1, 2, 50.0, src) if r.soft is None]
    assert hard[0].cap == pytest.approx(1.68 / 50.0)
    hard = [r for r in tier.rows(1, 3, 100.0, src) if r.soft is None]
    assert hard[0].cap == pytest.approx(0.027)
    plain = AP._Tier(7, "pav1", 0.027, 0.01, lift={})
    assert [r for r in plain.rows(1, 2, 50.0, src) if r.soft is None][0].cap == 0.027


def test_the_record_publishes_the_axes_and_the_census_reads_them_through_the_reader():
    ty = TaxiYield(7, "10/28", 0.027, 0.015, 0.027, AXIS)
    assert ty.as_dict()["axis"] == [1.0, 0.0, 0.02, 0.1]
    assert "axis" not in TaxiYield(7, "10/28", 0.027, 0.015, 0.027).as_dict()
    sys.path.insert(0, str(ROOT / "tools"))
    cg = pytest.importorskip("check_grade")
    assert cg.TAXI_YIELD_AXIS_TAG == TAXI_YIELD_AXIS_TAG

    def pair(cap, tags, transverse=False):
        return types.SimpleNamespace(cap=cap, way=types.SimpleNamespace(tags=tags),
                                     transverse_road=transverse,
                                     xa=0.0, ya=0.0, xb=40.0, yb=30.0)
    tags = {cg.TAXI_YIELD_CAP_TAG: "0.027", TAXI_YIELD_AXIS_TAG: "1.0 0.0 0.02 0.1"}
    assert cg._taxi_axis_pair_cap(pair(0.027, tags)) == pytest.approx(
        axis_cap(0.027, AXIS, 40.0, 30.0))
    assert cg._taxi_axis_pair_cap(pair(0.01, tags)) is None         # priced at another cap
    assert cg._taxi_axis_pair_cap(pair(0.027, tags, True)) is None
    assert cg._taxi_axis_pair_cap(pair(0.027, {cg.TAXI_YIELD_CAP_TAG: "0.027"})) is None


def test_verify_reads_the_published_axes_for_an_apron_only():
    from auto_patch_v2.verify.frame import Patch
    pub = {"taxi_yield_caps": [{"shape": 7, "cap": 0.027, "axis": list(AXIS)},
                               {"shape": 8, "cap": 0.027}]}
    p = types.SimpleNamespace(publication=pub)
    sh = lambda k, role: types.SimpleNamespace(key=k, role=role)    # noqa: E731
    assert Patch.taxi_axis(p, sh(7, "apron")) == pytest.approx(AXIS)
    assert Patch.taxi_axis(p, sh(8, "apron")) is None
    assert Patch.taxi_axis(p, sh(7, "stub")) is None
    assert math.isfinite(axis_cap(0.027, Patch.taxi_axis(p, sh(7, "apron")), 1.0, 1.0))
