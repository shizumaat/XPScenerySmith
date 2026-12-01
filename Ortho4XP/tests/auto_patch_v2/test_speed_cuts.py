"""#2206's cuts A-D: each is the uncut answer (A: the exact optimum), each
has its kill switch.  Headless, no corpus."""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import numpy as np
import pytest
import scipy.sparse as sp
import shapely
from auto_patch.engine_v2 import speed_cuts_off
from auto_patch_v2.airport import pack_local
from auto_patch_v2.classify import taxi_shoulder
from auto_patch_v2.geom import geos_memo, many_buffers
from auto_patch_v2.model import speed_cuts as cuts
from auto_patch_v2.solve import project, small_ipm
from shapely.geometry import GeometryCollection, LinearRing, LineString, Point, Polygon
from shapely.ops import unary_union


@pytest.fixture(autouse=True)
def _all_on():
    cuts.install(())
    yield
    cuts.install(())


# ── A: the interior point ───────────────────────────────────────────────
def _profile_qp(n: int = 1500, copies: int = 4):
    """A runway-like problem: steps and curvature of a noisy profile bounded
    from both sides, every row stated ``copies`` times at its own scale and
    with its own slack (LEMD's rows repeat)."""
    x0 = np.array([0.4 * np.sin(i / 37.0) + 0.02 * ((i * 7919) % 13 - 6) / 6.0
                   for i in range(n)])
    d1 = sp.diags([-1.0, 1.0], [0, 1], shape=(n - 1, n))
    d2 = sp.diags([0.5, -1.0, 0.5], [0, 1, 2], shape=(n - 2, n))
    one = sp.vstack([d1, -d1, d2, -d2]).tocsr()
    b1 = np.r_[np.full(2 * (n - 1), 0.015), np.full(2 * (n - 2), 0.004)]
    A = sp.vstack([one * (1.0 + 0.5 * k) for k in range(copies)]).tocsr()
    b = np.concatenate([b1 * (1.0 + 0.5 * k) + 1e-3 * k for k in range(copies)])
    return A, b, x0, np.where(np.arange(n) % 5 == 0, 3.0, 1.0)


def _kkt_gap(A, b, x0, w, x) -> float:
    """How far ``x`` is from the optimum: the non-negative least squares
    multipliers of the binding rows, ``|h(x-x0) + Aᵀy|∞``."""
    from scipy.optimize import lsq_linear
    act = np.flatnonzero(b - A @ x < 1e-7)
    g = 2.0 * w * (x - x0)
    if not act.size:
        return float(np.abs(g).max())
    M = A[act].T.tocsc()
    y = lsq_linear(M, -g, bounds=(0.0, np.inf), tol=1e-14, lsmr_tol=1e-14).x
    return float(np.abs(g + M @ y).max())


def test_the_interior_point_lands_on_the_optimum():
    A, b, x0, w = _profile_qp(300)
    x = small_ipm.solve(A, b, x0, w, 1e-9)
    assert x is not None and float((A @ x - b).max()) <= 1e-9
    assert _kkt_gap(A, b, x0, w, x) < 1e-6


def test_row_order_scale_and_duplicates_do_not_move_it():
    A, b, x0, w = _profile_qp(400)
    x = small_ipm.solve(A, b, x0, w, 1e-9)
    p = np.argsort([(i * 7919) % 100003 for i in range(A.shape[0])])
    y = small_ipm.solve(A[p], b[p], x0, w, 1e-9)
    assert np.abs(x - y).max() < 1e-8
    assert np.array_equal(x, small_ipm.solve(A, b, x0, w, 1e-9))     # bytes


def test_the_closed_forms():
    one = np.ones(1)
    assert small_ipm.solve(sp.csr_matrix([[1.0]]), np.array([2.0]), 3 * one, one, 1e-9
                           ) == pytest.approx(2.0, abs=1e-6)
    # a bound that does not bind, rows that do, unequal weights
    A = sp.csr_matrix([[1.0, 1.0], [1.0, 0.0], [0.0, 0.0]])
    x = small_ipm.solve(A, np.array([0.0, 50.0, 1.0]), np.array([3.0, 3.0]),
                        np.array([1.0, 2.0]), 1e-9)
    assert x == pytest.approx([-1.0, 1.0], abs=1e-6)


def test_no_rows_and_only_empty_rows():
    x0, w = np.array([1.0, 2.0]), np.ones(2)
    for A in (sp.csr_matrix((0, 2)), sp.csr_matrix((3, 2))):
        assert np.array_equal(small_ipm.solve(A, np.zeros(A.shape[0]), x0, w, 1e-9), x0)


def test_degenerate_pinned_and_dependent_rows():
    """A feasible set with no interior (an equality as two inequalities) and
    four rows through one vertex: an answer, if given, is the optimum."""
    A = sp.csr_matrix([[1.0, 0.0], [-1.0, 0.0], [0.0, 1.0], [1.0, 1.0], [2.0, 1.0]])
    b = np.array([0.5, -0.5, 1.0, 1.5, 2.0])
    x = small_ipm.solve(A, b, np.array([2.0, 2.0]), np.ones(2), 1e-9)
    assert x is None or x == pytest.approx([0.5, 1.0], abs=1e-5)


@pytest.mark.parametrize("A,b", [
    (sp.csr_matrix([[1.0], [-1.0]]), np.array([0.0, -1.0])),         # x ≤ 0, x ≥ 1
    (sp.csr_matrix([[1.0], [0.0]]), np.array([5.0, -1.0])),          # 0 ≤ -1
    (sp.csr_matrix([[1.0], [-1.0]]), np.array([0.0, -1.0e-6])),      # by a micron
])
def test_an_infeasible_problem_is_left_to_highs(A, b):
    assert small_ipm.solve(A, b, np.zeros(1), np.ones(1), 1e-9) is None


def test_unusable_numbers_are_left_to_highs():
    A = sp.csr_matrix([[1.0]])
    for b, x0, w in (([np.nan], [0.0], [1.0]), ([1.0], [np.inf], [1.0]), ([1.0], [0.0], [0.0])):
        assert small_ipm.solve(A, np.array(b), np.array(x0), np.array(w), 1e-9) is None


def test_the_projection_takes_it_for_a_large_problem_only(monkeypatch):
    seen = []
    monkeypatch.setattr(project._ipm, "solve", lambda *a: seen.append(a[0].shape) or None)
    A, b, x0, w = _profile_qp(60, copies=1)
    x, st = project._qp(A, b, x0, w)
    assert st == "optimal" and not seen
    big = sp.vstack([A] * 30).tocsr()
    assert big.shape[0] >= project._IPM_ROWS_MIN
    x2, st = project._qp(big, np.tile(b, 30), x0, w)         # the fallback answers
    assert st == "optimal" and seen == [big.shape] and np.abs(x - x2).max() < 1e-3
    cuts.install({cuts.PROJECTION_IPM})
    project._qp(big, np.tile(b, 30), x0, w)
    assert len(seen) == 1


def test_a_large_infeasible_problem_keeps_highs_word():
    n = project._IPM_ROWS_MIN
    A = sp.vstack([sp.identity(n), -sp.identity(n)]).tocsr()
    b = np.r_[np.zeros(n), np.zeros(n - 1), -1.0]
    x, st = project._qp(A, b, np.ones(n), np.ones(n))
    assert st.startswith("Infeasible") and np.array_equal(x, np.ones(n))


# ── B: the GEOS memo ────────────────────────────────────────────────────
def _road(n: int = 4000, dy: float = 0.0) -> LineString:
    return LineString([(i, dy + 3.0 * np.sin(i / 11.0)) for i in range(n)])


def test_served_answers_are_the_calls_bytes():
    a, b = _road(), _road(dy=2.0)
    raw = shapely.to_wkb(a.buffer(1.5)), shapely.to_wkb(unary_union([a, b]))
    with geos_memo.scope():
        for _ in range(3):
            assert (shapely.to_wkb(a.buffer(1.5)),
                    shapely.to_wkb(unary_union([a, b]))) == raw
        assert geos_memo.stats()["hit"] == 4 and geos_memo.stats()["miss"] == 2
        # other content, argument or operand order: never served
        a.buffer(1.25), a.buffer(1.5, quad_segs=4), unary_union([b, a])
        assert geos_memo.stats()["hit"] == 4
    assert geos_memo.stats() == {}


def test_a_hit_is_the_callers_own_object():
    a = _road()
    with geos_memo.scope():
        first = a.buffer(2.0)
        second, third = a.buffer(2.0), a.buffer(2.0)
        assert first is not second and second is not third
        shapely.prepare(second)
        assert not shapely.is_prepared(third) and not shapely.is_prepared(a.buffer(2.0))


def test_a_ring_and_the_line_of_its_coordinates_do_not_collide():
    pts = [(100 * np.cos(t), 100 * np.sin(t)) for t in np.linspace(0, 6.2, 4000)]
    ring = LinearRing(pts)
    line = LineString(ring.coords)
    assert shapely.to_wkb(ring) == shapely.to_wkb(line)
    want = [shapely.to_wkb(shapely.buffer(g, -1.0, single_sided=True)) for g in (ring, line)]
    with geos_memo.scope():
        got = [shapely.to_wkb(shapely.buffer(g, -1.0, single_sided=True)) for g in (ring, line)]
        assert got == want and geos_memo.stats()["hit"] == 0
        # inside a collection the type cannot be told: GEOS answers
        before = geos_memo.stats()
        shapely.buffer(GeometryCollection([ring]), 1.0)
        assert geos_memo.stats() == before


def test_the_precision_grid_is_part_of_the_content():
    """WKB carries no grid (LEMD, OMDB: a pavement's stations moved 0.5 m):
    the same coordinates on another grid are another call, and what is
    served stands on the grid GEOS answered on."""
    on = shapely.set_precision(_road().buffer(1.0), 0.01)
    off = shapely.from_wkb(on.wkb)
    want = [g.buffer(0.3) for g in (on, off)]
    assert want[0].wkb != want[1].wkb
    onward = [w.buffer(0.2).wkb for w in want]
    part = [shapely.MultiPolygon([g, Point(0, 900).buffer(5)]) for g in (on, off)]
    unions = [unary_union([p]) for p in part]
    with geos_memo.scope():
        for _ in range(2):
            for g, w, o, p, u in zip((on, off), want, onward, part, unions, strict=True):
                got = g.buffer(0.3)
                assert got.wkb == w.wkb and got.buffer(0.2).wkb == o
                assert shapely.get_precision(got) == shapely.get_precision(w)
                assert unary_union([p]).wkb == u.wkb
        assert geos_memo.stats()["hit"] >= 2


def test_operand_lists_do_not_collide():
    """Many operands against one multi-part of the same coordinates, a
    ``None`` among them, and a single geometry against a list of it."""
    p = [Polygon([(i, 0), (i + 0.5, 0), (i, 1)]) for i in range(1000)]
    want = shapely.union_all(p)
    with geos_memo.scope():
        for g in (p, [shapely.MultiPolygon(p)], [None, *p], [*p, None]):
            assert shapely.union_all(g).equals(want)
        assert geos_memo.stats()["hit"] == 0


def test_small_calls_and_other_forms_pass_through():
    with geos_memo.scope():
        Point(0, 0).buffer(1.0), unary_union([Point(0, 0)]), shapely.union_all([])
        shapely.buffer(np.array([_road(), _road()]), 1.0)
        shapely.union_all(np.array([[_road()], [_road()]]), axis=1)
        shapely.buffer(_road(), np.array([1.0, 2.0]))
        assert geos_memo.stats()["miss"] == 0
        with pytest.raises(TypeError):
            shapely.union_all([1, 2])


def test_memory_is_bounded_oldest_use_first(monkeypatch):
    a = _road()
    one = len(shapely.to_wkb(a.buffer(1.0)))
    monkeypatch.setattr(geos_memo, "MAX_BYTES", 5 * one // 2)
    with geos_memo.scope():
        a.buffer(1.0), a.buffer(1.0), a.buffer(1.0001), a.buffer(1.0)
        a.buffer(1.0002)                      # drops 1.0001, the older use
        s = geos_memo.stats()
        assert s["entries"] == 2 and s["peak_bytes"] <= 5 * one // 2 + one
        hits = s["hit"]
        a.buffer(1.0)
        assert geos_memo.stats()["hit"] == hits + 1
        a.buffer(1.0001)
        assert geos_memo.stats()["hit"] == hits + 1


def test_threads_share_it():
    a = _road()
    want = {d: shapely.to_wkb(a.buffer(d)) for d in (1.0, 1.5, 2.0)}
    with geos_memo.scope(), ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda d: (d, shapely.to_wkb(a.buffer(d))), [1.0, 1.5, 2.0] * 20))
        assert all(want[d] == w for d, w in got)


def test_scopes_nest_and_put_shapely_back():
    real = shapely.union_all, shapely.buffer
    with geos_memo.scope(False):
        assert (shapely.union_all, shapely.buffer) == real
    with pytest.raises(RuntimeError), geos_memo.scope(), geos_memo.scope():
        assert shapely.buffer is not real[1]
        raise RuntimeError
    assert (shapely.union_all, shapely.buffer) == real


# ── C: the pack's files ─────────────────────────────────────────────────
def test_a_resource_is_asked_once_a_build(tmp_path, monkeypatch):
    root = tmp_path / "pack"
    root.mkdir()
    (root / "a.obj").write_text("x", encoding="utf-8", newline="\n")
    (tmp_path / "out.obj").write_text("x", encoding="utf-8", newline="\n")
    dump = SimpleNamespace(placements=[SimpleNamespace(def_path=p, lon=0.0, lat=0.0) for p in
                                       ("a.obj", "b.obj", os.path.join("..", "out.obj")) * 3])
    asked = []
    real = pack_local._inside
    monkeypatch.setattr(pack_local, "_inside", lambda p, r: asked.append(p) or real(p, r))

    def rows():
        return [i for i, _pl in pack_local.admitted(dump, str(root), lambda _x, _y: True)]
    with pack_local.per_build():
        assert rows() == rows() == [0, 3, 6] and len(asked) == 2
    (root / "b.obj").write_text("x", encoding="utf-8", newline="\n")
    with pack_local.per_build():                 # the next build sees the new file
        assert rows() == [0, 1, 3, 4, 6, 7]
    cuts.install({cuts.PACK_MEMO})
    asked.clear()
    assert rows() == [0, 1, 3, 4, 6, 7] and len(asked) == 9


# ── D and the switches ──────────────────────────────────────────────────
def test_buffer_threads_follow_the_share(monkeypatch):
    from auto_patch_v2.airport import pool
    for room, want in ((1, many_buffers.WORKERS), (6, 6), (40, 8)):
        monkeypatch.setattr(pool, "budget", lambda room=room: room)
        assert taxi_shoulder._threads() == want
    cuts.install({cuts.BUFFER_THREADS})
    assert taxi_shoulder._threads() == many_buffers.WORKERS


def test_every_cut_has_its_variable():
    every = {cuts.GEOS_MEMO, cuts.PACK_MEMO, cuts.BUFFER_THREADS, cuts.PROJECTION_IPM}
    assert speed_cuts_off({}) == frozenset()
    names = ("O4_V2_GEOS_MEMO", "O4_V2_PACK_MEMO", "O4_V2_BUFFER_THREADS",
             "O4_V2_PROJECTION_IPM")
    assert speed_cuts_off(dict.fromkeys(names, "0")) == every
    cuts.install(every)
    assert not any(cuts.on(c) for c in every) and cuts.installed() == every
