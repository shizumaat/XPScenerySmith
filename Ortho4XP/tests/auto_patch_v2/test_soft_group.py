"""RULINGS 2026-12-03d (#2382): a group of plants (double-sided cards) or of
parts with no solid part is written whole; a group holding one solid part
that is not a card stays a group.  Told from geometry, never a name."""
import types

import numpy as np

from auto_patch_v2.airport.footprint_view import FREE
from auto_patch_v2.airport.obj8 import solid_components
from auto_patch_v2.airport.soft_group import card_components, soft_pids


def _geom(verts, tris):
    v = np.asarray(verts, dtype=float)
    t = np.asarray(tris, dtype=np.int64)
    return types.SimpleNamespace(vertices=v, solid=t, hardness=np.zeros(len(t), dtype=np.int8),
                                 tri_animated=lambda idx: False)


def _card(x0):
    """A double-sided vertical quad: four triangles, each with its back."""
    v = [(x0, 0, 0), (x0 + 1, 0, 0), (x0 + 1, 3, 0), (x0, 3, 0)]
    return v, [(0, 1, 2), (0, 2, 3), (2, 1, 0), (3, 2, 0)]


def _box(x0):
    """A closed box (12 triangles, no back faces)."""
    v = [(x0 + a, b, c) for a in (0, 1) for b in (0, 3) for c in (0, 1)]
    f = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
         (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    return v, f


def _join(*shapes):
    verts, tris = [], []
    for v, t in shapes:
        o = len(verts)
        verts += v
        tris += [(a + o, b + o, c + o) for a, b, c in t]
    return _geom(verts, tris)


def test_cards_are_double_sided_sheets_and_a_box_is_not():
    g = _join(_card(0.0), _box(5.0), _card(10.0))
    comps = solid_components(g)
    flags = card_components(g, comps)
    got = {int(c.cx): bool(f) for c, f in zip(comps, flags, strict=True)}
    assert got == {0: True, 5: False, 10: True}


def test_a_single_sided_quad_is_no_card():
    g = _geom([(0, 0, 0), (1, 0, 0), (1, 3, 0), (0, 3, 0)], [(0, 1, 2), (0, 2, 3)])
    assert not card_components(g, solid_components(g)).any()


def _part(pid, comp, h, at=None, feet=((0.0, 0.0, 0.0),)):
    x = float(pid if at is None else at) * 1e-3
    return types.SimpleNamespace(pid=pid, comp=comp, height_m=h, box=(x, 0.0, x + 1e-4, 1e-4),
                                 feet=feet)


def _plan(*members):
    return types.SimpleNamespace(units=[types.SimpleNamespace(members=list(members))])


def test_soft_groups_cards_or_no_solid_part():
    trees = types.SimpleNamespace(parts=(_part(1, 0, 9.0), _part(2, 1, 9.0)))
    props = types.SimpleNamespace(parts=(_part(3, 0, 1.0), _part(4, 1, 1.0)))
    house = types.SimpleNamespace(parts=(_part(5, 0, 6.0), _part(6, 1, 1.0)))
    cards = {id(trees): np.array([True, True]), id(props): np.array([False, False]),
             id(house): np.array([False, False])}
    groups = {1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 5, 7: FREE}
    got = soft_pids(_plan(trees, props, house), groups, lambda p: p.height_m >= 2.5,
                    lambda m: cards[id(m)])
    # trees (all cards) and props (no solid part) are soft; the house group
    # (one solid non-card) is not, and its low piece stays with it
    assert got == frozenset({1, 2, 3, 4})


def test_a_group_of_a_card_and_a_wall_is_not_soft():
    m = types.SimpleNamespace(parts=(_part(1, 0, 9.0), _part(2, 1, 9.0)))
    got = soft_pids(_plan(m), {1: 1, 2: 1}, lambda p: True,
                    lambda _m: np.array([True, False]))
    assert got == frozenset()


def test_an_unreadable_member_keeps_its_solid_groups():
    m = types.SimpleNamespace(parts=(_part(1, 0, 9.0), _part(2, 1, 1.0)))
    got = soft_pids(_plan(m), {1: 1, 2: 2}, lambda p: p.height_m >= 2.5, lambda _m: None)
    assert got == frozenset({2})

