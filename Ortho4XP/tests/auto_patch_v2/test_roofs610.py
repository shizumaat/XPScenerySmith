"""Issue #610 (lane roofs610, owner sim read of 1.0.391): roofs and a canopy
written at another building's zero.  Three general rules, each read off a
KCLT / KASE site and each red on main (the fuel-canopy anchor rule was
dropped by the owner, RULINGS 2026-10-14j):

* ``footprint_unit.cluster_zero_allowed``: a carried piece that stands over
  footed bodies, none of them in its rigid cluster, does not take the
  cluster's zero — KCLT's roof over ``005_ALB`` b0 rode ``007_ALB`` b8,
  7.5 m up;
* ``placement_body._atom_targets``: an atom made of components the plan
  holds no part for carries NO parts, never the whole group's;
* (``placement_atom.unit_rigid``'s roof witness was deleted with the
  contact bind by the grouping stage 3, RULINGS 2026-12-02a V6.)
"""
from __future__ import annotations

import types

from auto_patch_v2.airport import anchor_rule as _ar
from auto_patch_v2.airport import footprint_unit as FU
from auto_patch_v2.airport import placement_body as PB

# ── cluster_zero_allowed: what the piece stands over decides ────────────

def _cand(box):
    return types.SimpleNamespace(box=box)


def test_a_roof_over_another_building_does_not_take_the_cluster_zero():
    near = (40.0, -3.0, 40.0003, -2.9996)          # cluster member, 30 m off
    st = types.SimpleNamespace(footless=True)
    piece = (40.0005, -3.0, 40.0008, -2.9996)      # over building 7
    cands = [_cand(near)] + [_cand(piece)] * 7
    cnt: dict = {}
    # main's reading: within the reach, the cluster member carries it
    assert FU.cluster_zero_allowed([0], st, piece, cands, 100.0, cnt) == [0]
    # it stands over candidate 7, which is not in its cluster: search
    assert FU.cluster_zero_allowed([0], st, piece, cands, 100.0, cnt,
                                   over=lambda: {7}) == []
    assert cnt["cluster_zero_refused_stands_over_other"] == 1
    # it stands over its own cluster member: kept, that one first
    assert FU.cluster_zero_allowed([3, 0], st, piece, cands, 100.0, cnt,
                                   over=lambda: {0}) == [0, 3]
    # over nothing footed (a deck abutting its building): unchanged
    assert FU.cluster_zero_allowed([0], st, piece, cands, 100.0, cnt,
                                   over=lambda: set()) == [0]


# ── _atom_targets: an orphan atom carries no parts ──────────────────────

def test_an_orphan_only_atom_carries_no_parts(monkeypatch):
    part = types.SimpleNamespace(pid=11, comp=0, box=(40.0, -3.0, 40.0001, -2.9999),
                                 base_y=4.0, feet=())

    class _Cut:
        def part_tris(self, parts):
            return ((0, 1, 2),)

        def _comp_blocks(self, tris):
            return [[0], [1]]

        def comp_of(self, tris):
            return [0, 5]                 # component 5: no plan part

        def plan_box_of_tris(self, tris):
            return ((40.0, -3.0, 40.0001, -2.9999) if tris[0] == (0, 1, 2)
                    else (40.002, -3.0, 40.0021, -2.9999))

        def part_tops(self, raw):
            return [[4.0]]

    monkeypatch.setattr(PB, "_geom_ground", lambda *a: ((), (), None))
    raw0 = ([part], "building", _ar.Anchor("building", 40.0, -3.0, 0.0, "", 200.0),
            (), True, ((0, 1, 2), (3, 4, 5)), (), None)
    st = types.SimpleNamespace(cutter=_Cut(), raw=[raw0], boxes=[None],
                               part_boxes=[[(40.0, -3.0, 40.0021, -2.9999)]],
                               geom_boxes=None, part_tops=None, surface=None)
    out = PB._atom_targets(st, [0], reach_m=0.0)
    assert out == [[1], [2]], out
    assert [p.pid for p in st.raw[1][0]] == [11]
    assert st.raw[2][0] == [], "the orphan atom inherited the group's parts"


# ── the roof witness: part boxes, and never across two footprint units ──

_N = (40.0004, -3.0, 40.0009, -2.9995)             # north bay
_S = (40.0, -3.0, 40.0004, -2.9995)                # south bay, touching


# ── #1635: over the atom bound, the NEAREST atoms ask together ──────────

_DLON = 1.0 / (111320.0 * 0.766)                   # ~1 m of longitude at 40 N


def _row(n, x0_m, step_m):
    """``n`` 1 m plan boxes along a parallel, ``step_m`` apart."""
    return [(40.0, -3.0 + (x0_m + k * step_m) * _DLON,
             40.000009, -3.0 + (x0_m + k * step_m + 1.0) * _DLON) for k in range(n)]


def test_atoms_over_the_bound_are_joined_by_plan_proximity_never_across_the_reach():
    """LFLL ``OBJECTS_LY_27``: 62 roof pieces over one building and a row
    of lamp heads 600 m long were one carrier question past the bound, and
    the roof rode the lamps' group 1.48 m over its walls."""
    roof, lamps = _row(60, 0.0, 3.0), _row(6, 400.0, 150.0)
    got = PB._near_atoms(roof + lamps, PB.CARRIED_ATOMS_MAX, 100.0)
    assert got is not None and len(got) == 7
    assert sorted(len(g) for g in got) == [1] * 6 + [60]
    assert sorted(got, key=len)[-1] == list(range(60))          # the roof, whole
    # no gap within the reach brings it under the bound: the old answer
    assert PB._near_atoms(_row(70, 0.0, 150.0), PB.CARRIED_ATOMS_MAX, 100.0) is None
    assert PB._near_atoms(roof + lamps, PB.CARRIED_ATOMS_MAX, 0.0) is None


def test_a_carried_body_over_the_atom_bound_asks_per_near_group(monkeypatch):
    boxes = _row(60, 0.0, 3.0) + _row(6, 400.0, 150.0)

    class _Cut:
        def part_tris(self, parts):
            return tuple((3 * k, 3 * k + 1, 3 * k + 2) for k in range(len(boxes)))

        def _comp_blocks(self, tris):
            return [[k] for k in range(len(tris))]

        def comp_of(self, tris):
            return [-1] * len(tris)

        def plan_box_of_tris(self, tris):
            ks = [t[0] // 3 for t in tris]
            return (min(boxes[k][0] for k in ks), min(boxes[k][1] for k in ks),
                    max(boxes[k][2] for k in ks), max(boxes[k][3] for k in ks))

        def part_tops(self, raw):
            return [[4.0]]

    monkeypatch.setattr(PB, "_geom_ground", lambda *a: ((), (), None))
    part = types.SimpleNamespace(pid=1, comp=0, box=boxes[0], base_y=4.0, feet=())
    raw0 = ([part], "building", _ar.Anchor("building", 40.0, -3.0, 0.0, "", 200.0),
            (), True, (), (), None)
    st = types.SimpleNamespace(cutter=_Cut(), raw=[raw0], boxes=[None],
                               part_boxes=[[boxes[0], boxes[-1]]],
                               geom_boxes=None, part_tops=None, surface=None)
    out = PB._atom_targets(st, [0], reach_m=100.0)
    assert len(out) == 7 and len(st.raw) == 8
    assert sorted(len(st.raw[g[0]][5]) for g in out) == [1] * 6 + [60]
