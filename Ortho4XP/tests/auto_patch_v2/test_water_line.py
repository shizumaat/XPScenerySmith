"""Twins of the water-line levels (spec one-seat-s2d §10; RULINGS
2026-12-05b/d/e/f): the root is the seat's and the reader never moves it;
only a FLOOR founds a level; a resting floor more than a split under the
root is a lower level; a floor a storey up with nothing beneath, large,
with something standing on it and outside its own ground outline is an
upper level; walls, piers, roofs, canopies and bare slabs are none."""
from __future__ import annotations

import numpy as np
from auto_patch_v2.airport import underside_levels as U
from auto_patch_v2.geom.water_line import _edge_samples, rasterise_water

KW = {"slope_max": 0.01, "split_m": 0.5, "band_m": 1.0, "storey": 3.0, "frontage_m": 3.0,
      "standing_min": 0.05, "inside_max": 0.5}


def _box(x0, y0, x1, y1, z0, z1) -> np.ndarray:
    v = np.array([[x, y, z] for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)], float)
    f = [(0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3),
         (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5)]
    return np.array([[v[a], v[b], v[c]] for a, b, c in f])


def _sides(x0, y0, x1, y1, zb, zt) -> list:
    out = []
    for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)),
                 ((x0, y1), (x0, y0))):
        out.append([[a[0], a[1], zb], [b[0], b[1], zb], [b[0], b[1], zt]])
        out.append([[a[0], a[1], zb], [b[0], b[1], zt], [a[0], a[1], zt]])
    return out


def _skirt_slab(x0, y0, x1, y1, zt, zb) -> np.ndarray:
    """A top surface at ``zt`` with upright skirts down to ``zb`` (no bottom)."""
    top = [[[x0, y0, zt], [x1, y0, zt], [x1, y1, zt]], [[x0, y0, zt], [x1, y1, zt], [x0, y1, zt]]]
    return np.array(top + _sides(x0, y0, x1, y1, zb, zt), float)


def _post(x, y, zb, zt) -> np.ndarray:
    """An open post: four upright faces, no caps."""
    return np.array(_sides(x, y, x + 0.3, y + 0.3, zb, zt), float)


def _floor_ok(t: np.ndarray) -> np.ndarray:
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    return np.abs(n[:, 2]) >= 0.7 * np.linalg.norm(n, axis=1)


def _cells(*parts) -> "U._Water":
    """One group's water cells over its parts (each an array of triangles,
    its base the lowest of them), one cluster."""
    tris = np.concatenate(parts)
    base = np.concatenate([np.full(len(p), p[:, :, 2].min()) for p in parts])
    w = rasterise_water(tris, _floor_ok(tris), base, 1.0, "u")
    ii, jj = np.nonzero(np.isfinite(w.wl))
    e, n = w.centres(ii, jj)
    u, ed = w.under[ii, jj].astype(float), w.edge[ii, jj].astype(float)
    with np.errstate(invalid="ignore"):
        surf = np.isfinite(u) & ~(ed < u - U.LEVEL_DZ)
    return U._stacked(U._Water(e, n, np.fmin(u, ed), u, surf, w.wtread[ii, jj].astype(float),
                               w.ubase[ii, jj].astype(float), w.stand[ii, jj].astype(float),
                               np.full(len(ii), w.step)))


def _read(*parts, root=0.0, per_cell=False):
    c = _cells(*parts)
    gr = U._Ground(c, U._Grid(c), KW["band_m"], KW["frontage_m"])
    seen = []
    got = U.pad_read(c, gr, np.arange(len(c.h)), lambda held: seen.append(held) or root, KW,
                     per_cell=per_cell)
    return got, seen


def _levels(*parts, **kw):
    (root, levels, _rows), _seen = _read(*parts, **kw)
    return [(lv.kind, lv.y) for lv in levels]


def test_an_upright_face_has_its_bottom_edge():
    t = _box(0, 0, 0.5, 10, 2, 6)
    e, _n, z = _edge_samples(t, _floor_ok(t), 1.0)
    assert len(e) and abs(z.min() - 2.0) < 1e-9
    w = rasterise_water(t, _floor_ok(t), np.full(len(t), 2.0), 1.0)
    assert np.nanmin(w.wl) == 2.0


def test_a_deck_wholly_on_posts_is_no_level_of_its_own():
    t = [_box(0, 0, 40, 30, 5, 5.5)] + [_box(x, y, x + 0.5, y + 0.5, 0, 5)
                                         for x in (2, 37) for y in (2, 27)]
    assert _levels(*t) == []


def test_a_building_larger_than_its_columns_is_one_level_per_piece():
    """Owner question 1 (2026-12-05): per piece (the default) the slab over
    columns is no level; 12-05d's per-cell reading keeps the part with
    nothing beneath."""
    t = [_box(0, 0, 60, 30, 5, 5.3), _box(1, 1, 59, 29, 5.3, 9.0)] + [
        _box(x, y, x + 0.5, y + 0.5, 0, 5) for x in (5, 15) for y in (5, 25)]
    assert _levels(*t) == []
    assert _levels(*t, per_cell=True) == [("upper", 5.3)]       # at the slab top (D1)


def test_a_canopy_on_one_row_of_posts_is_no_level():
    t = [_box(0, 0, 20, 20, 0, 4), _box(20, 0, 40, 6, 4, 4.2)] + [
        _box(x, 5.5, x + 0.3, 5.8, 0, 4) for x in (24, 30, 36)]
    assert _levels(*t) == []


def test_a_floor_inside_a_closed_wall_ring_is_no_level():
    t = [_box(0, 0, 30, 0.3, 0, 8), _box(0, 29.7, 30, 30, 0, 8), _box(0, 0, 0.3, 30, 0, 8),
         _box(29.7, 0, 30, 30, 0, 8), _box(0.3, 0.3, 29.7, 29.7, 3, 3.2)]
    assert _levels(*t) == []


def test_a_slab_with_a_skirt_beside_a_lower_wall_is_a_level_at_its_top():
    t = [_box(0, 0, 30, 30, 0, 4.04), _skirt_slab(32, 0, 72, 30, 4.08, 3.44),
         _box(40, 5, 62, 25, 4.08, 10.0)]
    (root, levels, rows), _s = _read(*t)
    assert [(lv.kind, lv.y) for lv in levels] == [("upper", 4.08)]
    assert levels[0].beneath == 0 and levels[0].standing >= 0.05 and levels[0].inside < 0.5


def test_a_wide_roof_overhang_is_no_level():
    """12-05e (2): a roof skin jutting 8 m past its walls, nothing standing
    on it, with a 0.4 m fascia, is no level."""
    assert _levels(_box(0, 0, 30, 30, 0, 6), _skirt_slab(-8, -8, 38, 38, 6.3, 5.9)) == []


def test_a_jutting_floor_a_room_stands_on_is_no_level_per_piece():
    """The overhang lies over its walls: per piece something is beneath."""
    t = [_box(0, 0, 30, 30, 0, 6), _skirt_slab(-8, -8, 38, 38, 6.3, 5.9),
         _box(-7, 0, -1, 30, 6.3, 10.0)]
    assert _levels(*t) == []


def test_a_pit_below_the_seat_is_a_lower_level_and_the_root_stays():
    (root, levels, _r), seen = _read(_box(0, 0, 30, 30, 0, 4), _box(10, 10, 20, 20, -3.2, -3.0))
    assert root == 0.0 and [(lv.kind, lv.y) for lv in levels] == [("lower", -3.0)]
    assert len(seen) == 1 and seen[0][0].m2 >= 90          # the pit is held off the root


def test_pier_foundations_under_a_resting_road_are_no_level():
    road = _box(0, 0, 40, 10, -0.2, 0.0)
    piers = [_box(x, 4, x + 1, 5, -5, -0.2) for x in (5, 15, 25, 35)]
    assert _levels(road, *piers) == []


def test_a_wall_ring_with_no_floor_is_no_level():
    t = [_box(0, 0, 30, 0.3, -4, 4), _box(0, 29.7, 30, 30, -4, 4), _box(0, 0, 0.3, 30, -4, 4),
         _box(29.7, 0, 30, 30, -4, 4)]
    assert _levels(*t) == []


def test_walls_stepping_down_a_slope_are_no_level():
    t = [_box(10 * k, 0, 10 * k + 10, 0.3, -k, 3) for k in range(6)]
    assert _levels(*t) == []


def test_a_post_bottom_just_under_a_slab_stands_on_it():
    slab = _skirt_slab(0, 0, 30, 30, -3.0, -3.0)
    posts = [_post(x + 0.35, y + 0.35, -3.09, 0.0) for x in (5, 15, 25) for y in (5, 15, 25)]
    c = _cells(slab, *posts)
    assert c.surf.all()
    assert _levels(slab, *posts) == [("lower", -3.0)]


def test_a_hall_roof_inside_its_walls_is_no_level():
    walls = [_box(0, 0, 30, 0.3, 0, 8), _box(0, 29.7, 30, 30, 0, 8), _box(0, 0, 0.3, 30, 0, 8),
             _box(29.7, 0, 30, 30, 0, 8)]
    roof = [_box(0.3, 0.3, 29.7, 29.7, 8, 8.3), _box(5, 5, 25, 25, 8.3, 13)]
    (root, levels, rows), _s = _read(*walls, *roof, per_cell=True)
    assert levels == [] and rows and min(r.inside for r in rows) >= 0.5


def test_a_bare_raised_slab_with_nothing_standing_is_no_level():
    t = [_box(0, 0, 20, 30, 0, 10), _box(23, 0, 53, 30, 5, 5.3)]
    (root, levels, rows), _s = _read(*t)
    assert levels == [] and rows[0].beneath == 0 and rows[0].standing < 0.05
    room = _box(30, 5, 50, 25, 5.3, 9)                    # a room standing on it: a level
    assert _levels(*t, room) == [("upper", 5.3)]


def test_a_canopy_on_posts_keeps_its_root_at_the_posts():
    t = [_box(0, 0, 30, 20, 4, 4.3)] + [_box(x, y, x + 0.4, y + 0.4, 0, 4)
                                        for x in (1, 14, 28) for y in (1, 18)]
    (root, levels, _r), _s = _read(*t, root=0.0)
    assert root == 0.0 and levels == []


def test_an_ungrounded_roof_object_changes_no_root():
    t = [_box(0, 0, 30, 30, 0, 6), _box(-2, -2, 32, 32, 9, 9.4)]
    (root, levels, _r), seen = _read(*t, root=0.0)
    assert root == 0.0 and levels == [] and not seen[0]


def test_a_deck_raised_on_piers_below_the_root_is_no_lower_level():
    deck_on_piers = np.concatenate([_box(0, 0, 40, 10, -3.0, -2.8)] + [
        _box(x, 4, x + 1, 5, -8, -3.0) for x in (5, 15, 25, 35)])
    assert _levels(deck_on_piers) == []
    assert _levels(_box(0, 0, 40, 10, -3.0, -2.8)) == [("lower", -2.8)]   # resting: a level
