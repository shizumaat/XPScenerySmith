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


def test_no_row_spans_two_lower_levels_at_two_floors():
    """Two lower levels of one block at two floors (two underside slices):
    a road row naming both is withdrawn like one across a level's own riser
    (``constraints/riser``); moved from the retired ``low_extent`` twin."""
    import types

    from auto_patch_v2.constraints import riser
    from auto_patch_v2.model.constraints import Diff, Source

    def face(i, ref, role, ring):
        return types.SimpleNamespace(id=i, ref=ref, role=role, ring=ring, holes=())
    faces = {0: face(0, "b", "building", (1, 2)), 1: face(1, "b/p1", "building", (3, 4)),
             2: face(2, "b/p2", "building", (6, 7)), 3: face(3, "b/p1#strip", "building", (2, 3)),
             4: face(4, "r", "service_road", (4, 5, 6))}
    pm = types.SimpleNamespace(
        faces=faces, registries=types.SimpleNamespace(landings={
            "b/p1": {"block": "b", "kind": "low_level", "y_lo": -13.0},
            "b/p2": {"block": "b", "kind": "low_level", "y_lo": -11.5}}),
        ring_vertices=lambda ring: ring)
    src = Source("g", "r")
    rows = [Diff(4, 6, 0.01, 1.0, src),            # level to level: withdrawn
            Diff(6, 7, 0.01, 1.0, src),            # inside the extension: kept
            Diff(4, 5, 0.01, 1.0, src)]            # level to the road off it: kept
    counts: dict = {}
    assert riser.riser_exempt(rows, pm, counts) == rows[1:]
    assert counts["riser_rows_withdrawn"] == 1


def test_a_registered_region_on_the_block_does_not_hold_the_level(law):
    """12-04k (2)/(3), stage S2: the reader is the only level source, so a
    level whose area lies largely on a region a kept job registered on the
    block (here a landing) is still read and cut on the root's own faces."""
    e, _n = _grid()
    reg = Registries()
    reg.landings["building7/p9"] = {"kind": "landing", "block": "building7", "gid": 5}
    pads = [Region("building", "building7", box(0, 0, 60, H), None, None, "groundside", "cell"),
            Region("building", "building7/p9", box(60, 0, W, H), None, None, "groundside",
                   "cell")]
    counts: dict = {}
    slice_pads(pads, [], _airport(np.where(e > 40.0, -4.0, 0.0)), law, 0.5, counts, reg=reg,
               seat=_seat())
    lows = {k: v for k, v in reg.landings.items() if v.get("source") == "underside"}
    assert len(lows) == 1 and next(iter(lows.values()))["y_lo"] == -4.0
    assert "low_level_underside_overlaps" not in counts


def _wide_airport(tread: np.ndarray, extra: "np.ndarray | None" = None) -> SimpleNamespace:
    """One unit over a 140 x 60 m grid at the origin (the pad covers its
    west 80 m); ``extra`` a second map of the same unit's group (a deck
    stacked on the first)."""
    def one(t):
        nan = np.full(t.shape, np.nan)
        return SimpleNamespace(unit="u1", plan=np.isfinite(t),
                               layers=Layers(0.0, 0.0, 1.0, np.zeros(t.shape), nan, nan, nan, t))
    maps = {("k",): one(tread)}
    if extra is not None:
        maps[("k2",)] = one(extra)
    return SimpleNamespace(undersides=maps, clusters=[SimpleNamespace(id="u1", pids=(1,))])


def test_a_lower_level_beyond_the_pad_is_its_slice(law):
    """Owner answer Q1 (S2b): the slice follows the group's own footprint --
    a lower level standing almost wholly outside the layout pad is sliced
    there, a riser off the pad (MEASURED KATL Terminal F, -11 m)."""
    jj, ii = np.meshgrid(np.arange(140), np.arange(H))
    e = jj + 0.5
    t = np.where(e < 76.0, 0.0, -11.0)
    reg = Registries()
    counts: dict = {}
    out = slice_pads(_pad(), [], _wide_airport(t), law, 0.5, counts, reg=reg, seat=_seat())
    lows = {k: v for k, v in reg.landings.items() if v.get("source") == "underside"}
    assert list(lows) == ["building7/p1"]
    rec = lows["building7/p1"]
    assert rec["y_lo"] == -11.0 and rec["beyond_m2"] > 50 * H
    # the pieces beyond are recorded, so the plateau never reads them as the
    # block's outline (airside is king, ``pad_cut.plateau_cut``)
    from auto_patch_v2.planar.low_slices import BEYOND_RINGS
    from shapely.geometry import Polygon
    assert abs(sum(Polygon(rg).area for rg in rec[BEYOND_RINGS]) - rec["beyond_m2"]) < 1.0
    level = [r.polygon for r in out if r.ref == "building7/p1"]
    assert max(g.bounds[2] for g in level) > 130.0          # out to the group's edge
    pad = [r.polygon for r in out if r.ref == "building7"]
    assert all(g.distance(p) > 0.4 for g in level if g.bounds[0] >= 80.0 for p in pad)


def test_a_stacked_deck_stands_on_the_lower_ground():
    """One ground per plan cell: a deck at -8 over a road at -11 on one plan
    (two maps of one group) reads -11 there, -8 only where it is alone."""
    from auto_patch_v2.airport.underside_levels import group_contacts
    jj, _ii = np.meshgrid(np.arange(140), np.arange(H))
    e = jj + 0.5
    low = np.where(e < 100.0, -11.0, np.nan)
    deck = np.full(low.shape, -8.0)
    c = group_contacts(_wide_airport(low, deck), {("k",): 5, ("k2",): 5})[5]
    assert len(c.h) == 140 * H
    assert np.all(c.h[c.e < 100.0] == -11.0) and np.all(c.h[c.e > 100.0] == -8.0)
