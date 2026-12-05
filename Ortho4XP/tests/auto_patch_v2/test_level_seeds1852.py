"""THE ROADS UNDER A BUILDING ARE ITS ONE LOWER LEVEL (#1852, two-level round
4; ``planar/level_regions``, ``planar/cut_runout`` roads, ``constraints/
ramp_runout``).

KIAH's train station: walls a storey under its zero on a §20 conforming pad,
the terminal roads running through it.  The pad is cut into ONE flat lower
level at the walls' depth, tied to the terminal block it fronts; the roads
leaving it climb to their ground; a basement (no road through) mints
nothing; a support founds nothing.
"""
from __future__ import annotations

import types

import pytest
from auto_patch_v2.law import Law
from auto_patch_v2.planar import level_regions as LR
from shapely.geometry import box
from test_two_pads1214 import _airport, _wall

T = box(400.0, 0.0, 500.0, 100.0)        # the terminal's held block (D 30)
STN = box(500.0, 10.0, 540.0, 60.0)      # the station's pad, the station on it
AIR = box(400.0, 100.0, 500.0, 130.0)    # the terminal's apron


@pytest.fixture(scope="module")
def law():
    return Law.for_airport("ZZZZ")


def _station(y=-4.0):
    return [_wall(500.0, 10.0, 540.0, 60.0, y, 8)]


def _road(x0=480.0, x1=620.0, y=35.0):
    return types.SimpleNamespace(id=-1, points=[(x0, y), (x1, y)],
                                 tags={"highway": "service"})


def _cls():
    ring = tuple(AIR.exterior.coords)[:-1]
    return types.SimpleNamespace(cells=[types.SimpleNamespace(ring=ring, holes=(), role="apron")])


def _run(law, parts, tmp_path, roads=(), ground=lambda x, y: 26.0):
    A = _airport(parts, tmp_path, ground=ground)
    A.osm_ways = list(roads)
    A.frame.transformers = lambda: ((lambda lon, lat: (lon, lat)), (lambda x, y: (y, x)))
    return LR.level_seeds(A, _cls(), law)[0]

def test_a_basement_mints_nothing(law, tmp_path):
    seeds = _run(law, _station(), tmp_path, roads=())
    assert len(seeds) == 1 and seeds[0].passage is None


def test_walls_at_the_zero_seed_nothing(law, tmp_path):
    seeds = _run(law, _station(y=-1.0), tmp_path, roads=[_road()])
    assert seeds == ()


def test_a_support_founds_no_seed(law, tmp_path):
    pole = _wall(500.0, 10.0, 500.00001, 10.00001, -4.0, 8)
    pole.box = (10.0, 500.0, 10.00001, 500.00001)
    seeds = _run(law, [pole], tmp_path, roads=[_road()])
    assert seeds == ()


