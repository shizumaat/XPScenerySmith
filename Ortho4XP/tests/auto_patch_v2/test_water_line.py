"""Twins of the water-line levels (spec one-seat-s2c W1-W3; RULINGS
2026-12-05b/d): a deck wholly on posts is one level at the post bottoms; a
building larger than its columns is two; a canopy on a row of posts is
none; a floor inside a closed wall ring is interior; a slab with a 0.6 m
skirt beside a lower wall, columns standing on it, is a level at the slab
top; one ground per plan
cell (the lowest touch where two clusters stack); a roof -- a wide
overhang nothing stands on -- is no level (12-05e (2)), a floor a room
stands on is."""
from __future__ import annotations

import numpy as np
from auto_patch_v2.airport import underside_levels as U
from auto_patch_v2.geom.water_line import _edge_samples, rasterise_water

KW = {"slope_max": 0.01, "split_m": 0.5, "frontage_m": 3.0, "storey": 3.0}


def _box(x0, y0, x1, y1, z0, z1) -> np.ndarray:
    v = np.array([[x, y, z] for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)], float)
    f = [(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3),
         (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)]
    return np.array([[v[a], v[b], v[c]] for a, b, c in f])


def _skirt_slab(x0, y0, x1, y1, zt, zb) -> np.ndarray:
    """A top surface at ``zt`` with upright skirts down to ``zb`` (no bottom)."""
    top = [[[x0, y0, zt], [x1, y0, zt], [x1, y1, zt]], [[x0, y0, zt], [x1, y1, zt], [x0, y1, zt]]]
    out = list(top)
    for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)),
                 ((x0, y1), (x0, y0))):
        out.append([[a[0], a[1], zb], [b[0], b[1], zb], [b[0], b[1], zt]])
        out.append([[a[0], a[1], zb], [b[0], b[1], zt], [a[0], a[1], zt]])
    return np.array(out, float)


def _floor_ok(t: np.ndarray) -> np.ndarray:
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    return np.abs(n[:, 2]) >= 0.7 * np.linalg.norm(n, axis=1)


def _cells(*parts: np.ndarray) -> "U._Water":
    """One group's water cells over one or more clusters (W2)."""
    got = []
    for tris in parts:
        w = rasterise_water(tris, _floor_ok(tris), 1.0, "u")
        ii, jj = np.nonzero(np.isfinite(w.wl))
        e, n = w.centres(ii, jj)
        got.append((e, n, w.wl[ii, jj].astype(float), w.surface[ii, jj],
                    w.wtread[ii, jj].astype(float), np.full(len(ii), w.step),
                    w.stand[ii, jj].astype(float)))
    return U._stacked(U._Water(*(np.concatenate(a) for a in zip(*got, strict=True))))


def _levels(*parts):
    return [(lv.y, lv.root) for lv in U.water_levels(_cells(*parts), **KW).levels]


def test_an_upright_face_has_its_bottom_edge():
    t = _box(0, 0, 0.5, 10, 2, 6)
    e, _n, z = _edge_samples(t, _floor_ok(t), 1.0)
    assert len(e) and abs(z.min() - 2.0) < 1e-9
    w = rasterise_water(t, _floor_ok(t), 1.0)
    assert np.nanmin(w.wl) == 2.0


def test_a_deck_wholly_on_posts_is_one_level_at_the_post_bottoms():
    t = np.concatenate([_box(0, 0, 40, 30, 5, 5.5)]
                       + [_box(x, y, x + 0.5, y + 0.5, 0, 5) for x in (2, 37) for y in (2, 27)])
    r = U.water_levels(_cells(t), **KW)
    assert [(lv.y, lv.root) for lv in r.levels] == [(0.0, True)]
    assert r.levels[0].area_m2 > 1100            # the pad is the deck's hull


def test_a_building_larger_than_its_columns_is_two_levels():
    t = np.concatenate([_box(0, 0, 60, 30, 5, 5.3), _box(1, 1, 59, 29, 5.3, 9.0)]
                       + [_box(x, y, x + 0.5, y + 0.5, 0, 5) for x in (5, 15) for y in (5, 25)])
    assert _levels(t) == [(0.0, True), (5.3, False)]
    # the bare slab, nothing standing on it, is a roof (12-05e (2))
    bare = np.concatenate([_box(0, 0, 60, 30, 5, 5.3)]
                          + [_box(x, y, x + 0.5, y + 0.5, 0, 5) for x in (5, 15) for y in (5, 25)])
    assert _levels(bare) == [(0.0, True)]


def test_a_canopy_on_one_row_of_posts_is_no_level():
    t = np.concatenate([_box(0, 0, 20, 20, 0, 4), _box(20, 0, 40, 6, 4, 4.2)]
                       + [_box(x, 5.5, x + 0.3, 5.8, 0, 4) for x in (24, 30, 36)])
    assert _levels(t) == [(0.0, True)]


def test_a_floor_inside_a_closed_wall_ring_is_interior():
    t = np.concatenate([_box(0, 0, 30, 0.3, 0, 8), _box(0, 29.7, 30, 30, 0, 8),
                        _box(0, 0, 0.3, 30, 0, 8), _box(29.7, 0, 30, 30, 0, 8),
                        _box(0.3, 0.3, 29.7, 29.7, 3, 3.2)])
    r = U.water_levels(_cells(t), **KW)
    assert [(lv.y, lv.root) for lv in r.levels] == [(0.0, True)]
    assert any("interior" in p.cls for p in r.pieces)


def test_a_slab_with_a_skirt_beside_a_lower_wall_is_a_level_at_its_top():
    t = np.concatenate([_box(0, 0, 30, 30, 0, 4.04), _skirt_slab(30.5, 0, 70, 30, 4.08, 3.44)]
                       + [_box(x, 15, x + 0.5, 15.5, 4.08, 10.0) for x in (40, 50, 60)])
    r = U.water_levels(_cells(t), **KW)
    assert [(lv.y, lv.touch, lv.root) for lv in r.levels] == [(0.0, 0.0, True),
                                                                (4.08, 3.44, False)]


def test_a_deck_over_a_road_of_its_group_reads_the_lowest():
    road = _box(0, 0, 40, 10, -11.2, -11.0)
    deck = _box(0, 0, 40, 10, -8.0, -7.8)
    c = _cells(road, deck)
    assert len(c.h) == 400 and abs(float(np.max(c.h)) + 11.2) < 1e-6
    assert _levels(road, deck) == [(-11.0, True)]


def test_a_wide_roof_overhang_is_no_level():
    """12-05e (2): a roof skin jutting 8 m past its walls, nothing beneath
    and nothing standing on it, with a 0.4 m fascia, is no level."""
    t = np.concatenate([_box(0, 0, 30, 30, 0, 6), _skirt_slab(-8, -8, 38, 38, 6.3, 5.9)])
    r = U.water_levels(_cells(t), **KW)
    assert [(lv.y, lv.root) for lv in r.levels] == [(0.0, True)]
    assert any(p.cls.endswith("roof") and p.m2 > 1000 for p in r.pieces)


def test_a_jutting_floor_a_room_stands_on_is_a_level():
    """12-05e (3): the same overhang carrying a room on its jutting part."""
    t = np.concatenate([_box(0, 0, 30, 30, 0, 6), _skirt_slab(-8, -8, 38, 38, 6.3, 5.9),
                        _box(-7, 0, -1, 30, 6.3, 10.0)])
    assert _levels(t) == [(0.0, True), (6.3, False)]
