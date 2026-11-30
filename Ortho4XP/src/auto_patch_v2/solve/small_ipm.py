"""A SMALL INTERIOR POINT FOR THE RUNWAY PROJECTION (#2206, the 2026-11-30
profile, cut A): ``min Σ w (x − x0)²  s.t.  A x ≤ b``, ``w > 0``.

HiGHS's QP walks one active row at a time (LEMD: 66-71 s a call, and the
answer it stops at is 3.05e-5 m off the optimum, its objective 4-8 % above
it: its own regularisation, not a tie).  The problem is strictly convex with
a diagonal Hessian, so the normal matrix ``H + AᵀDA`` is sparse and a
Mehrotra predictor-corrector closes in 9-12 iterations (0.05 s).

The optimum is UNIQUE, so the answer names no path and follows no row order.
It is driven to ``MU_TOL`` (what two platforms' rounding can leave between
them is far below the 1 cm the patch publishes) and accepted only past
``MU_ACCEPT``; by strong convexity an accepted ``x`` is within
``sqrt(2 m μ / h_min)`` of the optimum.  ``None`` means "ask HiGHS": no
convergence (an infeasible problem always ends here, the multipliers
diverge), or a row of the FULL problem missed by more than the caller's
feasibility.  Infeasibility is HiGHS's to prove.  numpy and scipy only."""
from __future__ import annotations

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import splu

__all__ = ["solve"]

MU_TOL = 1.0e-15
MU_ACCEPT = 1.0e-12
#: LEMD closes in 12; an infeasible problem stops here
MAX_ITERATIONS = 40
_SYMMETRIC = {"SymmetricMode": True}


def _probe(n: int, seed: int) -> np.ndarray:
    """``n`` fixed numbers in ``[0, 1)`` with no pattern between neighbours
    (splitmix64; a regular sequence would give every step row one value)."""
    i = np.arange(seed << 32, (seed << 32) + n, dtype=np.uint64)
    z = (i + np.uint64(1)) * np.uint64(0x9E3779B97F4A7C15)
    z = (z ^ (z >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
    z = (z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
    return ((z ^ (z >> np.uint64(31))) >> np.uint64(11)) / float(1 << 53)


def _distinct(A: sp.csr_matrix, b: np.ndarray) -> tuple[sp.csr_matrix, np.ndarray]:
    """One row per direction, the tightest bound (LEMD: most rows repeat).
    Told apart by two fixed projections: a false match leaves a row out,
    which the full problem's feasibility check then reads."""
    nz = np.diff(A.indptr) > 0
    A, b = A[nz], b[nz]
    if not b.size:
        return A, b
    lead = np.abs(A.data[A.indptr[:-1]])
    S, r = (sp.diags(1.0 / lead) @ A).tocsr(), b / lead
    u, v = _probe(A.shape[1], 1), _probe(A.shape[1], 2)
    ku, kv = np.round(S @ u, 9), np.round(S @ v, 9)
    o = np.lexsort((r, kv, ku))
    first = np.r_[True, (np.diff(ku[o]) != 0) | (np.diff(kv[o]) != 0)]
    sel = np.sort(o[first])
    return S[sel], r[sel]


class _Normal:
    """``diag(h) + AᵀDA``, factorised on the first call's ordering."""

    def __init__(self, A: sp.csr_matrix, h: np.ndarray) -> None:
        self.A, self.AT, self.H = A, A.T.tocsr(), sp.diags(h)
        self.order: np.ndarray | None = None

    def factor(self, d: np.ndarray):
        M = (self.AT @ sp.diags(d) @ self.A + self.H).tocsc()
        if self.order is None:
            lu = splu(M, permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0,
                      options=_SYMMETRIC)
            self.order = np.argsort(lu.perm_c)
            return lu.solve
        q = self.order
        lu = splu(M[q][:, q].tocsc(), permc_spec="NATURAL", diag_pivot_thresh=0.0,
                  options=_SYMMETRIC)

        def solve_ordered(r: np.ndarray) -> np.ndarray:
            z = np.empty_like(r)
            z[q] = lu.solve(r[q])
            return z
        return solve_ordered


def _longest(v: np.ndarray, d: np.ndarray) -> float:
    """The longest step in ``[0, 1]`` that keeps ``v + a d`` non-negative."""
    neg = d < 0
    return min(1.0, float((-v[neg] / d[neg]).min())) if neg.any() else 1.0


def _mehrotra(A: sp.csr_matrix, b: np.ndarray, x0: np.ndarray, w: np.ndarray
              ) -> np.ndarray | None:
    h = 2.0 * w
    scale, normal = max(1.0, float(h.mean())), _Normal(A, h)
    x, best = x0.copy(), None
    s, y = np.maximum(b - A @ x, 0.1), np.full(len(b), 0.1 * scale)
    for _ in range(MAX_ITERATIONS):
        rd, rp = h * (x - x0) + normal.AT @ y, A @ x + s - b
        mu = float(s @ y) / len(y)
        if not (np.isfinite(mu) and np.isfinite(rd).all() and np.isfinite(rp).all()):
            break
        closed = (np.abs(rp).max() < 1e-9
                  and np.abs(rd).max() < 1e-7 * max(1.0, float(h.max())))
        if closed and mu < MU_ACCEPT * scale:
            best = x.copy()
            if mu < MU_TOL * scale:
                break
        solve_m = normal.factor(y / s)

        def step(rc: np.ndarray, rd=rd, rp=rp, s=s, y=y, solve_m=solve_m):
            dx = solve_m(-rd - normal.AT @ ((rc + y * rp) / s))
            ds = -rp - A @ dx
            return dx, ds, (rc - y * ds) / s
        dx, ds, dy = step(-s * y)
        a = min(_longest(s, ds), _longest(y, dy))
        aimed = float((s + a * ds) @ (y + a * dy)) / len(y)
        dx, ds, dy = step((aimed / mu) ** 3 * mu - s * y - ds * dy)
        a = min(1.0, 0.995 * min(_longest(s, ds), _longest(y, dy)))
        x, s, y = x + a * dx, s + a * ds, y + a * dy
    return best


def solve(A: sp.csr_matrix, b: np.ndarray, x0: np.ndarray, w: np.ndarray,
          feasibility: float) -> np.ndarray | None:
    """The optimum, every row of ``A x ≤ b`` held to ``feasibility``, or
    ``None`` (module doc)."""
    A = A.tocsr(copy=True)
    A.sum_duplicates()
    A.eliminate_zeros()
    b, x0, w = (np.asarray(v, float) for v in (b, x0, w))
    if not (w > 0).all() or not all(np.isfinite(v).all() for v in (b, x0, w, A.data)):
        return None
    Ad, bd = _distinct(A, b)
    if not bd.size:
        x = x0.copy()
    else:
        try:
            with np.errstate(all="ignore"):
                x = _mehrotra(Ad, bd, x0, w)
        except RuntimeError:                    # a singular factor
            x = None
    if x is None or (A.shape[0] and not float((A @ x - b).max()) <= feasibility):
        return None
    return x
