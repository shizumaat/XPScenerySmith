"""#2363 R3 twins (``planar/deck_footing``): a frame's bottom under the level
its inner walls stand on is its footing, never the road's floor;
the pad a bridge's own body makes is no pad over the road under it."""
from __future__ import annotations

import dataclasses as _dc
import types

import numpy as np
import pytest
from auto_patch_v2.classify.roles import Cell
from auto_patch_v2.law import Law
from auto_patch_v2.model.airport import OsmWay
from auto_patch_v2.planar import deck_footing as DF
from auto_patch_v2.planar.deck_bridge import DeckBridge
from shapely.geometry import box

LAW = Law.for_airport("")
TOP = 7.0


def _airport(roads=True):
    way = OsmWay(-7, "big_roads", ((0.0, -400.0), (0.0, 400.0)), False,
                 {"highway": "primary", "lanes": "2"})
    return types.SimpleNamespace(osm_ways=(way,) if roads else ())


def _deck(bottom=-6.0, floor_min=0.0):
    ring = tuple(box(-30.0, -15.0, 30.0, 15.0).exterior.coords[:-1])
    a = tuple((-30.0, y) for y in (-10.0, 0.0, 10.0))
    b = tuple((30.0, y) for y in (-10.0, 0.0, 10.0))
    return DeckBridge("dsf:obj1", "objects/deck.obj", ("dsf:obj1",), ring, a, b, 6.0, 6.0,
                      bottom, TOP, floor_min_m=floor_min)


def _box(x0, x1, y0, y1, z0=-15.0, z1=15.0):
    """The two long faces of a wall x0..x1 from y0 up to y1 (four triangles)."""
    v, t = [], []
    for x in (x0, x1):
        k = len(v)
        v += [(x, y0, z0), (x, y0, z1), (x, y1, z1), (x, y1, z0)]
        t += [(k, k + 1, k + 2), (k, k + 2, k + 3)]
    return v, t


def _frame(*walls):
    v, t = [], []
    for w in walls:
        vv, tt = _box(*w)
        t += [tuple(i + len(v) for i in q) for q in tt]
        v += vv
    v, t = np.array(v, dtype=float), np.array(t)
    cache = types.SimpleNamespace(geometry=lambda p: types.SimpleNamespace(vertices=v),
                                  genuine=lambda p: [types.SimpleNamespace(tris=t)])
    return cache, [types.SimpleNamespace(resolved="o", xy=(0.0, 0.0), heading_deg=0.0)]


OUTER = ((-26.0, -25.0, -6.0, 0.0), (25.0, 26.0, -6.0, 0.0),
         (-26.0, -25.0, 0.0, 4.0), (25.0, 26.0, 0.0, 4.0))
INNER = ((-8.0, -7.0, 0.0, 4.0), (7.0, 8.0, 0.0, 4.0))


def _footed(walls, db=None, airport=None):
    db, notes = db or _deck(), []
    cache, frame = _frame(*walls)
    return db, DF.footed(db, cache, frame, airport, LAW, (0.0, 1.0), (1.0, 0.0),
                         notes), notes


def test_the_level_the_inner_walls_stand_on_is_the_floor():
    _db, got, notes = _footed(OUTER + INNER)
    assert got.bottom_y == 0.0 and len(notes) == 1
    assert sorted({round(f[0], 2) for f in got.walls[2]}) == [-25.0, 25.0]
    assert got.walls[3] == ()


class _Dem:
    """Deck ground at ``TOP``; a road cut ``depth`` deep along x = 0."""
    provenance = {"synthetic": "deck cut"}

    def __init__(self, depth, pixel):
        self.depth, self.pixel = depth, pixel

    def z(self, x, _y):
        return TOP - self.depth if abs(x) <= 20.0 else TOP

    def bounds(self):
        return (-5000.0, -5000.0, 5000.0, 5000.0)

    def source_pixel_m(self):
        return (self.pixel, "inset")


@pytest.mark.parametrize("depth,pixel,zero", [
    (8.0, 5.0, -1.0),                 # the surveyed road, under the inner walls' feet
    (8.0, 30.0, None),                # a coarse model: the zero is the solve's
    (4.0, 5.0, None),                 # it clears less than clearance_m
    (13.0, 5.0, None)])               # under the footing itself
def test_a_footed_frame_is_rigid_and_stands_on_its_surveyed_road(depth, pixel, zero):
    """spec ramp2 R1 / R2: the floor is ALWAYS the level the inner walls
    stand on; where the road is surveyed the frame's zero is stated on it
    and its deck is that zero plus its top."""
    ap = _airport()
    ap.dem, ap.flat_site = _Dem(depth, pixel), None
    _db, got, notes = _footed(OUTER + INNER, None, ap)
    assert got.bottom_y == 0.0
    if zero is None:
        assert got.zero_z is None and got.deck_z == TOP
        assert "surveyed road" not in notes[0]
    else:
        assert got.zero_z == pytest.approx(zero, abs=0.01)
        assert got.deck_z == pytest.approx(zero + 6.0, abs=0.01)
        assert "stands on the surveyed road -1.00: deck 5.00, 2.00 m under" in notes[0]


def test_one_stated_piece_states_the_object():
    """R2: ``_walled_zero`` leaves a stated zero alone, and one stated piece
    states every piece of its object at that zero plus its own top."""
    from auto_patch_v2.planar.deck_bridge import _walled_zero
    a = _dc.replace(_deck(), zero_z=0.5, deck_z=6.5)
    b = _dc.replace(_deck(), top_a=5.0, top_b=5.0)
    notes = []
    got = _walled_zero([b, a], None, 5.0, 1.0, notes)
    assert [(d.zero_z, d.deck_z) for d in got] == [(0.5, 5.5), (0.5, 6.5)] and not notes


@pytest.mark.parametrize("case", ["one_bottom", "no_inner", "two_levels", "low", "ladder"])
def test_the_frame_s_bottom_stays_the_floor(case):
    walls, db = OUTER + INNER, _deck()
    if case == "one_bottom":                                # the inner walls reach it too
        walls = OUTER + ((-8.0, -7.0, -6.0, 4.0), (7.0, 8.0, -6.0, 4.0))
    elif case == "no_inner":
        walls = OUTER
    elif case == "two_levels":
        walls = OUTER + (INNER[0], (7.0, 8.0, -1.0, 4.0))
    elif case == "low":                                     # under clearance_m to the deck
        walls = OUTER + ((-8.0, -7.0, 2.0, 5.0), (7.0, 8.0, 2.0, 5.0))
    else:
        db = _deck(floor_min=5.0)
    db, got, notes = _footed(walls, db)
    assert got is db and not notes


def _cells(*rows):
    return types.SimpleNamespace(cells=tuple(
        Cell(i, role, ref, tuple(p.exterior.coords)[:-1], (), None, None, "airside", role, ev)
        for i, (role, ref, p, ev) in enumerate(rows)))


def test_the_bridge_s_own_body_is_no_pad(monkeypatch):
    cl = _cells(("building", "building1", box(-31.0, -16.0, 31.0, 16.0), {}),
                ("building", "building2", box(5.0, -5.0, 15.0, 5.0), {}),
                ("service_road", "r", box(-40.0, -40.0, -31.0, 40.0),
                 {"pad_touch": {"building1": 0.0}}))
    monkeypatch.setattr(DF._dc, "replace", _replace)
    got, notes = DF.own_pads_off(cl, (_deck(),), _airport())
    assert [c.ref for c in got.cells] == ["building2", "r"] and len(notes) == 1
    assert "pad_touch" not in got.cells[1].evidence
    # no road under it, or no deck: the pad stands
    assert DF.own_pads_off(cl, (_deck(),), _airport(roads=False)) == (cl, [])
    assert DF.own_pads_off(cl, (), _airport()) == (cl, [])


_REAL = _dc.replace


def _replace(obj, **kw):
    if isinstance(obj, types.SimpleNamespace):
        return types.SimpleNamespace(**{**vars(obj), **kw})
    return _REAL(obj, **kw)
