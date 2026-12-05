"""THE FINAL PROJECTION — the runway family's hard rows enforced EXACTLY
(owner RULINGS 2026-09-09y, closing 09v (3); spec
``docs/specs/auto-patch-v2/design-surface-spec.md`` §14).

The design solve prices the runway family's laws as an AUGMENTED
LAGRANGIAN: a constraint weight plus a multiplier loop.  Measured on real
airports at every weight (09r (3) / 09v), the multiplier sequence does not
converge — it oscillates while the one-sided active set re-forms under it —
so the solve ships a residual it cannot certify, and at HECA on 09y that
residual landed on RUNWAY rows: ``runway_transverse`` 1 (0.50 m) and
``runway_vertical_curve`` 4 (0.24-0.33 m), which the app's DEFECT gate
refuses.

So the runway family is settled by a SECOND, TINY problem after the design
solve, not by a better penalty:

    minimise  Σ_v (z_v − z_design_v)²        over the RUNWAY-FAMILY vertices
    subject to  every runway-family HARD row as a TRUE constraint
                (threshold pins are already fixed vertices, so they hold
                 exactly; transverse/crown, the vertical curve K, the
                 runway's max grade and the 5 % pavement ceiling are
                 inequalities)

with EVERY OTHER VERTEX FIXED at the value the design solve gave it.  A row
that couples a runway vertex to a fixed non-runway vertex keeps the fixed
value on its own side (it moves into the right-hand side); a hard row with
no free column at all constrains nothing here and is dropped — it is not
this projection's business, and it is not a runway DEFECT family either.

THE SET (stated, because everything else is fixed against it): the ring and
hole vertices of every face whose role is in
``law.tables.precedence.runway_family.members`` (``runway`` and
``runway_crossing``), plus the vertices of every ``runway_profile``
breakline — the RIDGE, which the vertical-curve and transverse readers both
read.  A reduced COLUMN is free only when EVERY vertex mapped to it lies in
that set: a ``Flat`` group straddling the boundary is one rigid unknown and
moving it would move pavement outside the family.

The DEFECT readers (``verify/runway.runway_transverse`` /
``runway_vertical_curve``) then read 0 BY CONSTRUCTION: the generator's hard
rows and those readers are twins of one law.  The surrounding sheet's rows
on runway vertices (strip ties, contact chains) are re-evaluated as report
figures only — the design report's family table is read AFTER the
projection.

TWO DEVIATIONS FROM THE RULING'S LETTER, both measured, both REPORTED for
the owner rather than decided here:

1. THE BAR IS THE LAW'S OWN "HELD", NOT ZERO.  The constraint is
   ``row ≤ bound + [design] hard_tol_m`` (0.02 m of surface), which is the
   law's own definition of a held row — under the census's per-node
   rounding envelope (``instrument.rounding_noise_m`` 0.03) and far under
   the rate readers' quantum (``coarse_noise_m`` 0.1), so a row held there
   can mint no DEFECT row.  Projecting to EXACT zero buys no reading and
   costs surface: measured at CYXY, where the design solve leaves 0.027 m
   and the DEFECT readers already read 0, the exact projection pulled the
   runway 2.16 m and took the census from 428 rows to 464.  At the held bar
   the same airport moves 0.038 m.
2. A COUPLED ROW THE PROJECTION'S OWN FIXING MADE INFEASIBLE IS WITHDRAWN.
   A row tying a runway vertex to a NON-runway vertex is solvable in the
   design solve, where both feet move, and can be unsolvable here.  The
   conflicting rows are found by an LP (:func:`_relax_lp`) and withdrawn by
   name-count in the report; every row whose feet are all inside the family
   stays a TRUE constraint, so the DEFECT families still read 0.  At CYXY
   and HECA under deviation 1 this arm does not run at all.
"""
from __future__ import annotations

import dataclasses as _dc
import time
import typing as _t

import numpy as np
import scipy.sparse as sp

from ..law import Law
from ..law.tables import design as design_law
from ..model import speed_cuts as _cuts
from ..model.planar import PlanarMap
from . import small_ipm as _ipm
from .rows import _law_sides, _one_matrix, _Reduction, _Side, _violation

__all__ = ["ProjectionReport", "ZoneClampReport", "ZONE_GENERATOR",
           "ZONE_RULING", "runway_family_vertices", "free_columns",
           "project_runway", "project_zone_bands", "project_after_solve",
           "zone_band_sides"]

#: The ridge: the breakline kind the runway profile (and the census's own
#: ``crown_spine``) is carried on.
RIDGE_KIND = "runway_profile"


@_dc.dataclass
class ProjectionReport:
    """What the final projection did — the report's ``runway_projection``
    block (owner RULINGS 2026-09-09y: "the report gains
    ``runway_projection`` (rows, max move, wall)")."""

    #: ``false`` only on the diagnostic arm (``[design] runway_projection``)
    ran: bool = False
    #: the runway-family vertices and the free columns they reduce to
    vertices: int = 0
    columns: int = 0
    #: the hard rows the projection constrains, and how many of those couple
    #: a free runway vertex to a FIXED foot outside the family
    rows: int = 0
    coupled_rows: int = 0
    #: hard rows the law states as EQUALITIES (``lo == hi``) — none today
    equalities: int = 0
    #: the worst hard-row violation BEFORE and AFTER (metres of surface)
    before_m: float = 0.0
    after_m: float = 0.0
    #: the worst left on a row whose feet are ALL inside the runway family —
    #: the DEFECT families' own population, 0 by construction
    after_family_m: float = 0.0
    #: THE ACTIVE NEIGHBOURHOOD: the rows the QP was actually solved over
    #: and how many cutting-plane rounds it took to close on the full set
    cut_rows: int = 0
    cut_rounds: int = 0
    #: the ELASTIC ARM (a coupled row the projection's own fixing made
    #: infeasible): how many rows were given slack, and the worst slack taken
    elastic_rows: int = 0
    elastic_slack_m: float = 0.0
    #: THE WITHDRAWN ROWS BY NAME (issue #133): one record per row the
    #: elastic arm withdrew — its generator and ruling, the slack the LP
    #: gave it, the violation it is left with, and its feet (vertex, roles,
    #: fixed, inside the runway family)
    withdrawn: list = _dc.field(default_factory=list)
    #: the largest |z − z_design| the projection paid for it
    max_move_m: float = 0.0
    wall_s: float = 0.0
    #: ``optimal`` / ``skipped`` (nothing to do) / the solver's own status
    #: word when it is neither — a NAMED failure, never a silent pass
    status: str = "skipped"

    def as_dict(self) -> dict[str, _t.Any]:
        return {"ran": self.ran, "vertices": self.vertices,
                "columns": self.columns, "rows": self.rows,
                "coupled_rows": self.coupled_rows,
                "equalities": self.equalities,
                "before_m": round(self.before_m, 6),
                "after_m": round(self.after_m, 6),
                "after_family_m": round(self.after_family_m, 6),
                "cut_rows": self.cut_rows, "cut_rounds": self.cut_rounds,
                "elastic_rows": self.elastic_rows,
                "elastic_slack_m": round(self.elastic_slack_m, 6),
                "max_move_m": round(self.max_move_m, 6),
                "wall_s": round(self.wall_s, 3), "status": self.status,
                **({"withdrawn": list(self.withdrawn)} if self.withdrawn
                   else {})}

    def line(self) -> str:
        if not self.ran:
            return f"runway projection (09y): {self.status}"
        return (f"runway projection (09y): {self.rows} hard rows "
                f"({self.coupled_rows} coupled to fixed feet; {self.cut_rows} "
                f"solved in {self.cut_rounds} cut round(s)) over "
                f"{self.columns} free columns / {self.vertices} runway "
                f"vertices, worst hard row {self.before_m:.4f} -> "
                f"{self.after_m:.6f} m (family rows {self.after_family_m:.6f}"
                + (f", {self.elastic_rows} elastic, worst slack "
                   f"{self.elastic_slack_m:.4f} m" if self.elastic_rows else "")
                + f"), max move {self.max_move_m:.3f} m, "
                f"{self.wall_s:.2f} s ({self.status})")


def runway_family_vertices(planar: PlanarMap, law: Law) -> set[int]:
    """THE SET (module docstring): every ring and hole vertex of a
    runway-family face, plus every ``runway_profile`` breakline vertex."""
    members = set(law.tables.precedence.runway_family.members)
    out: set[int] = set()
    for f in planar.faces.values():
        if f.role not in members:
            continue
        for ring in (f.ring, *f.holes):
            out.update(planar.ring_vertices(ring))
    for b in planar.breaklines.values():
        if b.kind == RIDGE_KIND:
            out.update(b.vertices(planar))
    return out


def free_columns(red: _Reduction, vertices: _t.AbstractSet[int]) -> np.ndarray:
    """The reduced columns the projection may move: a column is free only
    when EVERY vertex mapped to it lies in ``vertices`` (a ``Flat`` group
    straddling the family's boundary is one rigid unknown, and moving it
    would move pavement the projection has fixed)."""
    free = np.zeros(red.n_cols, dtype=bool)
    seen = np.zeros(red.n_cols, dtype=bool)
    for v in range(len(red.col)):
        c = int(red.col[v])
        if c < 0:
            continue
        if v in vertices:
            if not seen[c]:
                seen[c] = True
                free[c] = True
        else:
            free[c] = False
    return free


def _row_record(planar: PlanarMap, red: _Reduction, S: _t.AbstractSet[int],
                side: _Side, slack: float, x: np.ndarray) -> dict[str, _t.Any]:
    """One WITHDRAWN row by name (issue #133): who minted it, the slack the
    relaxation LP gave it, and each foot — vertex id, the roles of the faces
    around it, whether the reduction FIXED it (a pin) and whether it lies in
    the runway family."""
    terms, _hi, row = side
    feet = []
    for v, c in terms:
        v = int(v)
        pv = planar.vertices.get(v)
        roles = sorted({planar.faces[f].role for f in pv.incident_faces
                        if f in planar.faces}) if pv is not None else []
        col = int(red.col[v])
        feet.append({"v": v, "c": round(float(c), 4), "roles": roles,
                     "fixed": col < 0, "family": v in S,
                     "z": round(float(x[col]), 3) if col >= 0 else None})
    src = getattr(row, "source", None)
    return {"generator": getattr(src, "generator", "?"),
            "ruling": getattr(src, "ruling", "?"),
            "slack_m": round(slack, 4), "feet": feet}


def _scaled(A: sp.csr_matrix, b: np.ndarray, sel: np.ndarray
            ) -> tuple[sp.csr_matrix, np.ndarray]:
    """The selected rows in METRES of surface: a law row is stated in its
    own units (a Δz row in metres, a vertical-curve row in grade change, a
    rate row in curvature), so each row and its target are divided by
    ``Σ|c| / 2`` — the same normalisation the design solve's hard rows
    carry, so "0.02 m" means one thing in both places."""
    As = A[sel]
    rowsum = np.asarray(abs(As).sum(axis=1)).ravel()
    sc = np.ones(As.shape[0])
    good = rowsum > 0.0
    sc[good] = 2.0 / rowsum[good]
    return (sp.diags(sc) @ As).tocsr(), sc * b[sel]


#: THE ACTIVE NEIGHBOURHOOD: a row further inside its bound than this
#: cannot bind a minimum-change projection, so the first QP is solved
#: without it and the loop adds back anything the answer actually violates
#: (exact on termination — a relaxation whose optimum is feasible for the
#: full problem IS its optimum).  Measured at HECA: 1.00 m keeps 12,641 of
#: 17,062 rows and closes in one round.  Solver constants, not law values.
_NEAR_M = 0.25
_CUT_ROUNDS_MAX = 8
#: a row the answer violates by more than this is ADDED to the neighbourhood
_FEAS_M = 1.0e-6
#: ...and the projection has CLOSED when no row is out by more than this —
#: HiGHS's own primal feasibility is asked for at ``_PRIMAL_TOL`` and lands
#: a little above it on a real airport (measured CYXY: a few times 1e-6),
#: so the closure test carries two decades of headroom and still sits 100x
#: under the elevation materiality (0.01 m) and 300x under the census's
#: rounding envelope (0.03 m).  A row held here can mint no defect row.
_CLOSED_M = 1.0e-4
_PRIMAL_TOL = 1.0e-9

#: The right-hand side a WITHDRAWN row takes (the elastic arm): unreachable,
#: so the row constrains nothing while its columns keep every other row they
#: carry.  A solver constant, not a law value.
_DROPPED_BOUND = 1.0e6

#: THE QP's WORK BUDGET (issue #994).  HiGHS's QP is a DENSE-NULLSPACE
#: active set (``design_qp``'s docstring): each iteration pays for the
#: nullspace it has grown, so a projection that must move thousands of
#: columns never finishes in any useful time.  Measured on KEDW's capture
#: (15,321 free columns, 117,826 rows, the elastic arm): 70,800 iterations
#: and 222 s to HiGHS's own "nullspace limit of 4000" — Solve error, design
#: surface kept, RSS past 5 GB — and the next stage-1 pass paid it again.
#: The projection is a TOUCH-UP over a family that is small by construction;
#: a QP that has not closed in this many iterations is reported by name and
#: the design surface kept, which is what the unbounded run ended in too.
#: Measured: 10,000 iterations cost 9.3 s on that problem.  CYXY and KLAX
#: never reach the QP (their projections are "held by the solve").  A
#: solver constant, not a law value; deterministic (never a wall clock).
_QP_ITERATIONS_MAX = 10_000
#: a QP of at least this many rows goes to the interior point first
#: (``solve/small_ipm``, #2206): below it HiGHS answers in milliseconds.
#: A solver constant, not a law value.
_IPM_ROWS_MIN = 5_000
#: the status word :func:`_qp` returns when the budget stopped it — the
#: caller's memo reads it to stop the next pass paying the same budget
OVER_BUDGET = "over the projection's QP budget"


def _qp(A: sp.csr_matrix, rhs: np.ndarray, x0: np.ndarray, w: np.ndarray,
        verbose: bool = False) -> tuple[np.ndarray, str]:
    """``min Σ w (x − x0)²  s.t.  A x ≤ rhs`` — a large one through the
    interior point when it closes, else through HiGHS's QP, held to
    :data:`_QP_ITERATIONS_MAX`.  Returns ``(x, "optimal")`` or
    ``(x0, status word)``; a budget stop's word starts :data:`OVER_BUDGET`."""
    if A.shape[0] >= _IPM_ROWS_MIN and _cuts.on(_cuts.PROJECTION_IPM):
        got = _ipm.solve(A, rhs, x0, w, _PRIMAL_TOL)
        if got is not None:
            return got, "optimal"
    import highspy
    inf = highspy.kHighsInf
    h = highspy.Highs()
    h.setOptionValue("output_flag", bool(verbose))
    h.setOptionValue("primal_feasibility_tolerance", _PRIMAL_TOL)
    h.setOptionValue("qp_iteration_limit", _QP_ITERATIONS_MAX)
    m, n = A.shape
    h.addVars(n, np.full(n, -inf), np.full(n, inf))
    h.changeColsCost(n, np.arange(n, dtype=np.int32), -2.0 * w * x0)
    h.addRows(m, np.full(m, -inf), rhs, int(A.nnz),
              A.indptr[:-1].astype(np.int32), A.indices.astype(np.int32), A.data)
    # ``0.5 xᵀQx + cᵀx`` with a DIAGONAL ``Q = 2w`` is ``Σ w (x−x0)²`` up to
    # a constant
    h.passHessian(n, n, highspy.MatrixFormat.kColwise,
                  np.arange(n + 1, dtype=np.int32),
                  np.arange(n, dtype=np.int32), 2.0 * w)
    rc = h.run()
    st = h.getModelStatus()
    if st != highspy.HighsModelStatus.kOptimal:
        word = h.modelStatusToString(st)
        # the budget, or HiGHS's own nullspace ceiling: both are the dense
        # nullspace outgrowing the problem, and neither closes next pass
        if st == highspy.HighsModelStatus.kIterationLimit or (
                st == highspy.HighsModelStatus.kSolveError
                and int(h.getInfo().qp_iteration_count) > 0):
            word = f"{OVER_BUDGET} ({word})"
        return x0, f"{word} [rc {rc}, {m} rows x {n} columns]"
    return np.asarray(h.getSolution().col_value, float)[:n], "optimal"


def _relax_lp(A: sp.csr_matrix, rhs: np.ndarray, elastic: np.ndarray,
              verbose: bool = False, *, cost: np.ndarray | None = None,
              duals: list | None = None, dual_form: bool = False,
              tie_rank: "np.ndarray | _t.Callable[[], np.ndarray] | None" = None,
              tie_tol: float = 0.0,
              info: dict | None = None) -> tuple[np.ndarray, str]:
    """The LEAST TOTAL RELAXATION of the ``elastic`` rows' bounds that makes
    ``A x ≤ rhs`` solvable: an LP in ``(x, s)`` minimising ``Σ s`` with
    ``A x − s ≤ rhs`` and ``s ≥ 0`` on those rows only.  Returns the
    per-row relaxation (0 everywhere else).

    Why an LP and not slack columns inside the QP: HiGHS's active-set QP
    ERRORS on the elastic model (measured at CYXY — "Non-convex" with a
    semi-definite Hessian, "Unbounded" with a tiny one, an internal error
    with a unit one), while its LP solves the same feasibility question
    without complaint.  The QP then runs on the shape it does handle: the
    original rows with the relaxed right-hand side and no extra columns.

    ``cost`` (per row, read at the elastic rows; default 1) PRICES each
    row's relaxation — §5a's law hierarchy (``solve/feasibility.py``, owner
    RULINGS 2026-09-30be/30bf) puts the relaxation on the lowest tier a
    conflict contains.  ``duals``, when a list, receives the LP's row duals
    (the conflict's SUPPORT: a non-zero dual is a row the optimum leans on).

    ``dual_form`` (every row elastic) solves the SAME LP through its dual —
    ``min bᵀy  s.t.  Aᵀy = 0,  0 ≤ y ≤ cost`` — whose equality rows are the
    COLUMNS (tens of thousands) instead of the rows (hundreds of
    thousands): measured on HECA's §5a pass-1b hard set (623,702 rows x
    19,906 columns) 9.4 s against the primal's 32.1 s, the same optimum
    (weighted relaxation 3.7736486e7 both).  ``x`` is the dual's row duals,
    each row's relaxation ``max(0, A x − b)``; ``duals`` receives ``y``.

    ``tie_rank`` (``dual_form`` only; spec §61 (5), owner RULINGS
    2026-10-09e) BREAKS THE TIE AMONG EQUAL OPTIMA.  The optimum's VALUE is
    unique but the relaxation set that attains it is not — which of two
    equally-cheap rows carries the slack followed the ROW ORDER the simplex
    was handed.  When the first LP relaxes any row beyond ``tie_tol``, a
    second LP over the SAME rows, held on the first one's optimal face,
    minimises ``Σ tie_rank·s`` — so the set earliest in the caller's
    canonical order is the one returned.  The face is stated exactly, by
    complementary slackness against the first LP's ``y``: a row with
    ``y < cost`` carries no slack in ANY optimum (its bound stays hard), a
    row with ``y > 0`` is tight in every optimum (an equality).  In this
    dual form that is the same model with other column bounds, re-run from
    the first LP's basis.  Tiers, weights and the optimum are untouched: an
    answer that costs more than the first LP's is REFUSED and the first
    kept (``info["tie"]`` names which happened, ``info["tie_wall_s"]`` what
    it cost)."""
    import highspy
    inf = highspy.kHighsInf
    m, n = A.shape
    ns = int(elastic.sum())
    if not ns:
        return np.zeros(m), "optimal"
    if dual_form:
        if ns != m:
            raise ValueError("_relax_lp dual_form: every row must be elastic")
        c_y = np.ones(m) if cost is None else np.asarray(cost, float)
        AT = A.T.tocsr()
        h = highspy.Highs()
        h.setOptionValue("output_flag", bool(verbose))
        h.addVars(m, np.zeros(m), c_y)
        h.changeColsCost(m, np.arange(m, dtype=np.int32),
                         np.asarray(rhs, float))
        h.addRows(n, np.zeros(n), np.zeros(n), int(AT.nnz),
                  AT.indptr[:-1].astype(np.int32),
                  AT.indices.astype(np.int32), AT.data)
        h.run()
        st = h.getModelStatus()
        if st != highspy.HighsModelStatus.kOptimal:
            return np.zeros(m), str(h.modelStatusToString(st))
        sol = h.getSolution()
        x = np.asarray(sol.row_dual, float)[:n]
        y = np.asarray(sol.col_value, float)[:m]
        if duals is not None:
            duals.append(y)
        slack = np.maximum(np.asarray(A @ x).ravel() - rhs, 0.0)
        if tie_rank is not None and bool((slack > tie_tol).any()):
            # (a callable: the ranks are only derived when there is a choice)
            rank = tie_rank() if callable(tie_rank) else tie_rank
            slack = _tie_break(h, A, rhs, c_y, y, slack,
                               np.asarray(rank, float), info)
        return slack, "optimal"
    S = sp.csr_matrix((-np.ones(ns), (np.flatnonzero(elastic), np.arange(ns))),
                      shape=(m, ns))
    M = sp.hstack([A, S], format="csr")
    h = highspy.Highs()
    h.setOptionValue("output_flag", bool(verbose))
    h.addVars(n + ns, np.concatenate([np.full(n, -inf), np.zeros(ns)]),
              np.full(n + ns, inf))
    c_s = (np.ones(ns) if cost is None
           else np.asarray(cost, float)[np.flatnonzero(elastic)])
    h.changeColsCost(n + ns, np.arange(n + ns, dtype=np.int32),
                     np.concatenate([np.zeros(n), c_s]))
    h.addRows(m, np.full(m, -inf), rhs, int(M.nnz),
              M.indptr[:-1].astype(np.int32), M.indices.astype(np.int32), M.data)
    h.run()
    st = h.getModelStatus()
    if st != highspy.HighsModelStatus.kOptimal:
        return np.zeros(m), str(h.modelStatusToString(st))
    sol = h.getSolution()
    if duals is not None:
        duals.append(np.asarray(sol.row_dual, float)[:m])
    sv = np.asarray(sol.col_value, float)[n:]
    out = np.zeros(m)
    out[elastic] = np.maximum(sv, 0.0)
    return out, "optimal"


def _tie_break(h: _t.Any, A: sp.csr_matrix, rhs: np.ndarray, cost: np.ndarray,
               y: np.ndarray, slack: np.ndarray, rank: np.ndarray,
               info: dict | None) -> np.ndarray:
    """:func:`_relax_lp`'s second LP (``tie_rank``; spec §61 (5)): ``h`` is
    the solved dual-form model, ``y`` its optimum and ``slack`` the
    relaxation it gave.  Returns the canonical relaxation, or ``slack``
    itself when the second LP does not end optimal or would cost more."""
    import highspy
    t0 = time.perf_counter()
    inf = highspy.kHighsInf
    m, n = A.shape
    may = y >= cost * (1.0 - 1e-9)       # may carry slack in SOME optimum
    tight = y > 1e-9                     # tight in EVERY optimum
    lo = np.where(tight, -inf, 0.0)
    up = np.where(may, rank, inf)
    h.changeColsBounds(m, np.arange(m, dtype=np.int32), lo, up)
    h.run()
    verdict = "kept"
    out = slack
    if h.getModelStatus() != highspy.HighsModelStatus.kOptimal:
        verdict = "not optimal: " + str(h.modelStatusToString(h.getModelStatus()))
    else:
        x2 = np.asarray(h.getSolution().row_dual, float)[:n]
        s2 = np.maximum(np.asarray(A @ x2).ravel() - rhs, 0.0)
        c1, c2 = float(cost @ slack), float(cost @ s2)
        if c2 <= c1 * (1.0 + 1e-7) + 1e-7:
            verdict = "canonical"
            out = s2
        else:
            verdict = f"refused: {c2:.9g} > the optimum {c1:.9g}"
    if info is not None:
        info["tie_cost_delta"] = (float(cost @ out) - float(cost @ slack))
        info["tie"] = verdict
        info["tie_wall_s"] = time.perf_counter() - t0
        info["tie_rows"] = int(may.sum())
    return out


def _kept(rep: ProjectionReport, x: np.ndarray, t0: float, status: str,
          verbose: bool) -> tuple[np.ndarray, ProjectionReport]:
    """The projection did not settle: the DESIGN vector goes back unchanged
    with its reason named — never a silently worse surface."""
    rep.status = status
    rep.after_m = rep.before_m
    rep.wall_s = time.perf_counter() - t0
    if verbose:
        print(f"    [design/project] NOT OPTIMAL: {rep.status}")
    return x, rep


def project_runway(planar: PlanarMap, law: Law, base: _t.Any, x: np.ndarray,
                   *, stacked: tuple[sp.csr_matrix, np.ndarray] | None = None,
                   memo: dict | None = None,
                   verbose: bool = False,
                   raw: tuple | None = None) -> tuple[np.ndarray, ProjectionReport]:
    """Project the design solve's ``x`` onto the runway family's hard rows
    (module docstring).  Returns the projected column vector and the report;
    on anything but an optimal QP the DESIGN vector is returned unchanged
    with the solver's status named — never a silently worse surface.

    ``stacked`` is the design solve's OWN ``(A1, b1)`` — the one-sided rows
    over the reduced columns, hard rows already divided into metres of
    surface.  Re-assembling it here costs 4.5 s at HECA (234,850 rows) for a
    matrix the caller is holding, so the pipeline hands it over; a caller
    with none (a twin, a replay) passes nothing and it is rebuilt.  The
    one-way SPLIT the design solve applies to that matrix never touches a
    hard row (no hard ruling head is a one-way head), so the two readings
    are the same matrix on this population.

    ``memo`` (one dict per design solve, the caller's) carries a QP budget
    stop (:data:`_QP_ITERATIONS_MAX`, issue #994) from one pass to the next,
    so a runway family too large for the QP pays the budget once."""
    rep = ProjectionReport()
    t0 = time.perf_counter()
    if not bool(design_law(law).runway_projection):
        rep.status = "off (law [design] runway_projection = false)"
        return x, rep
    red: _Reduction = base.red
    one: list[_Side] = base.one
    # the RUNWAY-FIRST hold (``solve/runway_first``, RULINGS 2026-11-02a (4))
    # is not a runway law: it orders the solve, the design solve met it or
    # §5a demoted it, and this projection settles the runway's OWN rows
    from .runway_first import HOLD_RULING
    hard = np.asarray([k for k in base.hard
                       if one[k][2].source.ruling.split(" (")[0].strip() != HOLD_RULING],
                      dtype=np.int64)
    if not hard.size or red.n_cols == 0:
        return x, rep
    S = runway_family_vertices(planar, law)
    rep.vertices = len(S)
    free = free_columns(red, S)
    rep.columns = int(free.sum())
    if not rep.columns:
        return x, rep

    # THE LAW'S OWN EQUALITIES (``lo == hi``) whose ruling head is hard: the
    # generator states none today (the runway family's rows are all
    # two-sided bands, and the threshold pins are FIXED vertices, not rows),
    # but a future one would be a hard row this projection must hold, so it
    # is stated here rather than assumed away.  ``rep.equalities`` names how
    # many were found.
    heads = frozenset(design_law(law).hard_rulings)
    eq_sides = [s for s in base.eqs
                if s[2].source.ruling.split(" (")[0].strip() in heads]
    one_all = list(one)
    eq_i: list[int] = []
    for terms, hi, row in eq_sides:
        eq_i.append(len(one_all))
        one_all.append((terms, hi, row))
        one_all.append((tuple((v, -c) for v, c in terms), -float(hi), row))
    rep.equalities = len(eq_sides)
    if eq_i:
        hard = np.concatenate([hard, np.asarray(
            [k for i in eq_i for k in (i, i + 1)], dtype=np.int64)])
        one = one_all

    if stacked is not None and not eq_i:
        A1, b1 = stacked
        Ah, bh = A1[hard], b1[hard]
    elif raw is not None and eq_i and raw[2] == eq_i[0]:
        # #1270: ``raw`` is the stage's own ``_one_matrix(base.one, red)``
        # (``(A1, b1, len(base.one))``); the equality pairs are rows of
        # their own, so the stack is that matrix over theirs, row for row
        A_eq, b_eq = _one_matrix(one[raw[2]:], red)
        A1 = sp.vstack([raw[0], A_eq], format="csr")
        b1 = np.concatenate([raw[1], b_eq])
        Ah, bh = _scaled(A1, b1, hard)
    else:
        A1, b1 = _one_matrix(one, red)
        Ah, bh = _scaled(A1, b1, hard)
    # the rows this projection OWNS: those carrying at least one free column
    touch = np.asarray((abs(Ah)[:, free] > 0).sum(axis=1)).ravel()
    sel = np.flatnonzero(touch > 0)
    if not sel.size:
        return x, rep
    Ah, bh = Ah[sel], bh[sel]
    fixed = ~free
    n_free = np.asarray((abs(Ah)[:, free] > 0).sum(axis=1)).ravel()
    n_all = np.asarray((abs(Ah) > 0).sum(axis=1)).ravel()
    rep.rows = int(Ah.shape[0])
    rep.coupled_rows = int(np.count_nonzero(n_free < n_all))
    # a row's FIXED feet keep the design solve's value: they move to the
    # right-hand side, exactly as a pinned vertex already does
    # THE BAR IS THE READER'S, NOT ZERO (deviation, reported — see the
    # module docstring's last paragraph): the constraint is the law's own
    # definition of HELD, ``row ≤ bound + [design] hard_tol_m`` (0.02 m of
    # surface, under the census's per-node rounding envelope of 0.03 and far
    # under the rate readers' 0.1 quantum), so a held row can mint no DEFECT
    # row.  Projecting to EXACT zero instead buys no reading and costs
    # surface: measured at CYXY, a 0.027 m residual — already inside the
    # envelope, already DEFECT-free — pulled the runway 2.16 m and took the
    # census from 428 rows to 464.
    held = float(design_law(law).hard_tol_m)
    rhs = bh + held - np.asarray(Ah[:, fixed] @ x[fixed]).ravel()
    Ar = Ah[:, free].tocsr()
    x0 = x[free]
    # reported against the LAW's own bound, never the held bar
    rep.before_m = float(np.max(np.maximum(Ar @ x0 - rhs + held, 0.0)))

    # NOTHING TO SETTLE: the design solve already holds every row of this
    # family at the law's HELD bar, so the projection IS the identity and the
    # QP is not built at all (measured at OTHH, where the hard set settles on
    # its own: 4.45 s of solver for a max move of 0.000 m).
    if float(np.max(Ar @ x0 - rhs)) <= 0.0:
        rep.after_m = rep.before_m
        rep.ran = True
        rep.status = "held by the solve (nothing to settle)"
        rep.wall_s = time.perf_counter() - t0
        if verbose:
            print("    " + rep.line())
        return x, rep

    # the WEIGHT of a column is how many vertices it carries: the objective
    # is Σ over VERTICES of (z − z_design)², and a Flat group is one column
    # standing for many vertices
    cnt = np.zeros(red.n_cols)
    cols = red.col[red.col >= 0]
    np.add.at(cnt, cols.astype(np.int64), 1.0)
    w = np.maximum(cnt[free], 1.0)

    # A ROW FOOTED ON A FIXED VERTEX IS COUPLED TOO (§38 (2); owner RULINGS
    # 2026-09-13ah).  ``n_all`` counts the row's nonzeros in the REDUCED
    # matrix, and a vertex the reduction eliminated — a CIFP threshold, a
    # water datum, a TILE-SEAM PIN — carries no column at all, so a row
    # tying one free runway vertex to two fixed seam pins read
    # ``n_free == n_all`` and was judged self-contained.  It is not: its
    # other feet are fixed, which is exactly the condition the elastic arm
    # below was written for ("solvable in the design solve, where both feet
    # move, unsolvable here").  Measured at SPLP with the seam as a pin: the
    # QP is infeasible, the relaxation LP has NO elastic row to give slack
    # to and is infeasible too, and the projection returns the design
    # surface with its runway rows uncertified.  The coupling test therefore
    # reads the ROW'S OWN TERMS, where a fixed foot is still visible.
    hard_sel = hard[sel]
    fixed_foot = np.fromiter(
        (any(int(red.col[v]) < 0 for v, _c in one[int(k)][0]) for k in hard_sel),
        dtype=bool, count=int(hard_sel.size))
    coupled = (n_free < n_all) | fixed_foot
    rep.coupled_rows = int(np.count_nonzero(coupled))
    # THE ACTIVE NEIGHBOURHOOD (a cutting plane, exact on termination).  Of
    # the 17,062 rows HECA's runway family carries, all but a few hundred sit
    # metres inside their bound and no minimum-change projection can bring
    # them to it.  The QP is solved over the rows within ``_NEAR_M`` of their
    # bound, then EVERY row is re-read: any row the answer violates is added
    # and the QP re-solved.  The loop ends when the full population is
    # satisfied, so the result is the same point the all-rows QP gives —
    # measured at HECA, in a fraction of the time.
    # THE BUDGET IS PAID ONCE PER SOLVE (issue #994): a QP that ran over
    # :data:`_QP_ITERATIONS_MAX` here is over it again in the next pass,
    # whose runway family is the same size — the caller's ``memo`` carries
    # the first stop, and every later pass keeps its design surface at once.
    if memo is not None and memo.get("over_budget"):
        return _kept(rep, x, t0, f"not run: {memo['over_budget']} in an "
                     "earlier pass — design surface kept", verbose)
    near = (Ar @ x0 - rhs) > -_NEAR_M
    xf, st = np.asarray(x0), "optimal"
    for _round in range(_CUT_ROUNDS_MAX):
        rep.cut_rounds += 1
        xf, st = _qp(Ar[near], rhs[near], x0, w, verbose)
        if st != "optimal":
            break
        add = ((Ar @ xf - rhs) > _FEAS_M) & ~near
        if not add.any():
            break
        near |= add
    rep.cut_rows = int(near.sum())
    if st == "optimal" and (np.max(Ar @ xf - rhs) > _CLOSED_M):
        st = "cutting plane did not close"           # fall through to the full QP
    if st != "optimal" and not st.startswith(OVER_BUDGET):
        xf, st = _qp(Ar, rhs, x0, w, verbose)
    if st != "optimal" and not st.startswith(OVER_BUDGET):
        # THE COUPLED ROWS CAN BE INFEASIBLE, AND THAT IS THE PROJECTION'S
        # OWN DOING (measured on the ``ridge`` fixture with a 4 m ridge
        # kink): a row that ties a runway vertex to a NON-runway vertex is
        # solvable in the design solve, where both feet move, and can be
        # unsolvable here, where this projection has just fixed one of them.
        # A refusal would ship the runway DEFECTs the projection exists to
        # remove, so the second arm gives those rows — and ONLY those — an
        # elastic slack at a large LINEAR penalty (exact-penalty: the slack
        # is 0 wherever the hard problem is feasible).  Every row whose feet
        # are all inside the family stays a TRUE constraint, so the DEFECT
        # families still read 0 by construction; the report names the arm
        # and the worst slack.  A second failure returns the design surface
        # unchanged with the solver's own word.
        slack, st_lp = _relax_lp(Ar, rhs, coupled, verbose)
        if st_lp != "optimal":
            st = f"{st} / the relaxation LP: {st_lp}"
        else:
            # THE CONFLICT IS A SET OF ROWS, NOT A BUDGET.  Relaxing every
            # coupled row's bound BY the LP's own slack vector solves a
            # different problem — the LP minimises total slack with no regard
            # for distance, and the QP under its corner moved CYXY 2.29 m.
            # The rows the LP has to give slack to are the conflict itself
            # (CYXY: 18 of 826), so those rows — and only those — are
            # WITHDRAWN from this projection and reported by count and by the
            # size of the conflict; every other row stays a true constraint
            # and the QP is again the minimum change.
            drop = slack > _FEAS_M
            rep.elastic_rows = int(drop.sum())
            rep.elastic_slack_m = float(slack.max())
            r2 = rhs.copy()
            r2[drop] = _DROPPED_BOUND
            xf, st = _qp(Ar, r2, x0, w, verbose)
            rep.withdrawn = [_row_record(planar, red, S, one[int(hard_sel[i])],
                                         float(slack[i]), x)
                              for i in np.flatnonzero(drop)]
            if st == "optimal":
                for rec, i in zip(rep.withdrawn, np.flatnonzero(drop)):
                    rec["after_m"] = round(float((Ar[i] @ xf)[0] - rhs[i] + held), 4)
            if st == "optimal":
                st = "optimal (elastic on the coupled rows)"
    rep.wall_s = time.perf_counter() - t0
    if st.startswith(OVER_BUDGET):
        # named in the log whatever the verbosity: the next app log must say
        # which projection ran out of budget and how big it was
        print(f"    [design/project] {st}: {rep.columns} free columns, "
              f"{rep.rows} hard rows, {rep.elastic_rows} withdrawn, "
              f"{rep.wall_s:.1f} s — design surface kept")
        if memo is not None:
            memo["over_budget"] = st
    if not st.startswith("optimal"):
        return _kept(rep, x, t0, st, verbose)
    out = x.copy()
    out[free] = xf
    v = Ar @ xf - rhs + held
    rep.after_m = float(np.max(np.maximum(v, 0.0)))
    # §50.3 A PROJECTION MAY NEVER RETURN A WORSE SURFACE THAN THE ONE IT
    # WAS GIVEN (Fable 2026-09-18, spec §50.3; findings fix-shape item 2).
    # The elastic arm WITHDRAWS coupled rows, and ``coupled`` includes
    # every pin-FOOTED row of the runway's own family (the ``fixed_foot``
    # test above), so a withdrawn family row is a DEFECT by construction:
    # at TFFJ this trade bought a 0.085 m residual a 1.718 m move and a
    # -21.8 % break at a threshold.  Both numbers are already read against
    # the LAW's own bound over ALL rows, withdrawn ones included, so the
    # guard needs no reader and no new law.  Under §50.1 it does not fire
    # — ONCE the yielded runway is held to its pin line: at KASE (#133,
    # RULINGS 2026-09-30ad) the profile rows alone, each held at
    # ``hard_tol_m``, let the design drift 0.94 m of total shortfall off
    # the pins; with the neighbouring pavement fixed here the QP was
    # infeasible, the LP took its slack on the RWY 33 pin's own rows
    # (end zone 1.76 m, ceiling 1.06 m, two K rows, and 9 ceiling rows to
    # the cross connector) and this guard refused.  The envelope
    # (``runway_profile.yield_envelope``) removes that at its root; every
    # withdrawn row is named in ``rep.withdrawn``.
    if rep.after_m > rep.before_m + held:
        rep.status = (f"refused: worst hard row {rep.before_m:.4f} -> "
                      f"{rep.after_m:.4f} m ({rep.elastic_rows} rows "
                      f"withdrawn) — design surface kept")
        rep.after_m = rep.before_m
        rep.ran = False
        rep.max_move_m = 0.0
        rep.wall_s = time.perf_counter() - t0
        if verbose:
            print("    " + rep.line())
        return x, rep
    inner = ~coupled
    rep.after_family_m = (float(np.max(np.maximum(v[inner], 0.0)))
                          if inner.any() else 0.0)
    rep.max_move_m = float(np.max(np.abs(xf - x0))) if xf.size else 0.0
    rep.status = st
    rep.ran = True
    rep.wall_s = time.perf_counter() - t0
    if verbose:
        print("    " + rep.line())
    return out, rep


# ── THE RUNWAY PROFILE BLOCK (spec §21.2 (4)) ───────────────────────────


# ── §32 THE ZONE BAND IS PROJECTED, LIKE THE RUNWAY ─────────────────────
# (Fable 2026-09-12, RULINGS 2026-09-12ag; spec §32 (1))
#
# The runway family is the only family the solve CERTIFIES: everything
# above this line is about it.  Every other family is a 300-weight
# quadratic that can ship its residual, and at LEMD the adjacent-ground
# corridor shipped 8.10 m of it on ONE vertex — node -12917 of
# ``adjacent_ground:taxi:E:zone2#65``, an 8 m inverted cone 3 m from
# taxiway E's lip and 486 m beside 14R/32L, the census's worst
# ``strip_seam_tear`` and the cockpit block's first CRITICAL VISUAL find.
#
# Putting the zone rows in the HARD set was REFUTED (``constraints/
# zones.py`` docstrings: KCLT / CYXY / SPLP / SPJC / OTHH went
# hard-infeasible on a rigid pad's rim carrying two bands).  This is the
# other half of the runway's own answer and it needs no LP at all: the
# corridor row governs ONE ground vertex against pavement FEET THE SOLVE
# HAS ALREADY FIXED (``follows = v``, RULINGS 2026-09-09b (3)), so its
# feasible set for that vertex is a closed interval and the projection
# onto it is a clamp.
#
# THE DISCIPLINE IS ``free_columns``', restated for this population: a
# reduced column is clampable only when EVERY vertex mapped to it is a
# zone-governed ground vertex.  That is not a nicety — it is what keeps
# the two REFUTED classes out by construction:
#
#   * a rigid PAD's rim.  ``zone_bands`` gives the band to the ONE rim
#     vertex nearest a lip and to no other (the ``Flat`` carries the
#     level); the group's other rim vertices are therefore ungoverned,
#     the column is impure, and the pad is never levelled off one rim
#     vertex's band — the exact contradiction that went infeasible at
#     KCLT on 2026-09-05.
#   * a ``Flat`` straddling pavement.  Its pavement vertices are
#     ungoverned, so the group is never moved and the runway projection
#     above cannot be undone by this one.
#
# AND §32 (4), PURITY OF A POST-SOLVE PROJECTION (Fable 2026-09-13; owner
# RULINGS 2026-09-13ac).  Membership purity is not enough.  A column every
# one of whose vertices IS governed can still carry a hard row this
# projection does not answer for, and the clamp then answers its own row
# and MINTS that one — nothing re-reads it afterwards.  That is how merged
# main shipped its worst hard row: two pad-rim ground vertices 3 cm apart,
# both governed, clamped into their own bands INDEPENDENTLY, and the
# ``pad_slope_max`` ceiling between them opened.  So a column carrying a
# FOREIGN hard row is refused and left to the solve
# (:func:`foreign_hard_columns`, counted as ``hard_columns``).  MEASURED at
# LEMD off a fresh main capture, the arm alone: the worst violated hard row
# 0.0985 -> 0.0299 m (4 rows -> 3), for ONE column of 4,850 refused and the
# corridor's own reading BIT-IDENTICAL (worst zone miss 8.1029 -> 1.756762 m
# on both arms, owned 0).  The test is stated once so every projection that
# follows takes it.
#
# ORDER: after the runway projection, before emit.  The runway family's
# vertices carry no zone row (``zone_bands`` skips ``own_law``), and no
# clampable column holds one, so the two projections are disjoint and
# this one cannot disturb a certified runway row.
#
# THE BOUNDS ARE READ IN COLUMN SPACE off the ROW ITSELF, from the input
# ``x`` only, and applied together: the projection is simultaneous, so it
# does not depend on the order columns are visited.  A vertex's rows are
# the pocket rule's (``zone_bands``): the NEAREST pavement contributes
# floor and ceiling, every farther class its floor alone.  Their
# intersection is normally non-empty; where it is not — a farther
# pavement's floor above the nearest's ceiling — the vertex is moved to
# the interval midpoint, which MINIMISES the worst of the two rows, and
# the count is reported as ``conflicts``.  Nothing here invents a
# precedence the law has not stated.

@_dc.dataclass
class ZoneClampReport:
    """What the zone projection did — the report's ``zone_projection``
    block (spec §32)."""

    ran: bool = False
    #: the zone rows read, and the governed ground vertices they name
    rows: int = 0
    vertices: int = 0
    #: the columns actually clamped, and the governed vertices whose
    #: column is IMPURE (a Flat carrying pavement or a pad's far rim) or
    #: FIXED — reported, never silently dropped
    columns: int = 0
    impure_columns: int = 0
    #: §32 (4) PURITY: governed columns REFUSED because they carry a hard
    #: row this projection does not own (a pad ceiling, a pavement ceiling,
    #: a runway row) — left to the solve, never clamped independently
    hard_columns: int = 0
    fixed_vertices: int = 0
    #: how many clamped columns actually moved, and how many had an EMPTY
    #: band intersection (moved to the midpoint instead)
    moved: int = 0
    conflicts: int = 0
    #: the worst zone-row miss BEFORE and AFTER, in metres of surface
    before_m: float = 0.0
    after_m: float = 0.0
    #: the worst miss left on a row the projection OWNS (a clamped
    #: column, non-conflicting) — 0 by construction
    after_owned_m: float = 0.0
    max_move_m: float = 0.0
    wall_s: float = 0.0
    status: str = "skipped"

    def as_dict(self) -> dict[str, _t.Any]:
        return {"ran": self.ran, "rows": self.rows, "vertices": self.vertices,
                "columns": self.columns,
                "impure_columns": self.impure_columns,
                "hard_columns": self.hard_columns,
                "fixed_vertices": self.fixed_vertices,
                "moved": self.moved, "conflicts": self.conflicts,
                "before_m": round(self.before_m, 6),
                "after_m": round(self.after_m, 6),
                "after_owned_m": round(self.after_owned_m, 6),
                "max_move_m": round(self.max_move_m, 6),
                "wall_s": round(self.wall_s, 3), "status": self.status}

    def line(self) -> str:
        if not self.ran:
            return f"zone projection (12ag): {self.status}"
        return (f"zone projection (12ag): {self.rows} corridor rows over "
                f"{self.vertices} ground vertices, {self.columns} columns "
                f"clamped ({self.impure_columns} impure, "
                f"{self.hard_columns} carrying a foreign hard row, "
                f"{self.fixed_vertices} fixed vertices, {self.moved} moved, "
                f"{self.conflicts} empty bands), worst zone miss "
                f"{self.before_m:.4f} -> {self.after_m:.6f} m "
                f"(owned {self.after_owned_m:.6f}), max move "
                f"{self.max_move_m:.3f} m, {self.wall_s:.2f} s "
                f"({self.status})")


#: The generator whose rows this projection owns (``constraints/zones.GEN``).
ZONE_GENERATOR = "zones"

#: The RULING HEAD of the corridor rows — matched EXACTLY, never by
#: prefix: ``zones.strip_transverse`` mints its rows under the head
#: ``zones.adjacent_ground.runway.band_max_down strip tie`` from the same
#: generator, and a ``startswith`` would sweep it in.  The strip tie is
#: NOT a per-vertex band against fixed feet — it is two-sided against a
#: runway-family edge the runway projection has just moved — so it is
#: left alone and re-read as a report figure.
ZONE_RULING = "zones.adjacent_ground"

#: THE CORRIDOR ROWS THIS PROJECTION OWNS, as ``(generator, ruling head)``
#: pairs matched exactly: the zone bands, and — the same class of row, ONE
#: ground vertex (``follows``) against runway feet the staged solve has
#: already fixed — the RUNWAY-END PROFILE chords (owner RULINGS
#: 2026-10-12q (1); ``constraints/strips._end_foot_rows``).  Priced at the
#: law weight alone a 3 m fill at a band's end shipped a 3 cm residual the
#: census read as a row (CYCG 15, the band's corner: 2.17 m over a 2.14 m
#: bound) — the exact class §32 (1) was written for.
#: ``solve`` imports nothing of ``constraints`` (``test_model.test_
#: dependency_direction``): the strips generator's name and head are
#: spelled here as the zone pair is, and ``tests/auto_patch_v2/
#: test_runway_end_profile.py`` holds them equal to the generator's own.
#: The end profile's chord head: the SENIOR corridor row (:func:`senior_band`).
END_PROFILE_HEAD = "rulesets.end_skirt runway-end profile chord"
CORRIDOR_RULINGS: tuple[tuple[str, str], ...] = (
    (ZONE_GENERATOR, ZONE_RULING),
    ("strips", END_PROFILE_HEAD),
)


def senior_band(lo_s: np.ndarray, hi_s: np.ndarray, lo_j: np.ndarray,
                hi_j: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """THE CORRIDOR BAND with the RUNWAY-END PROFILE SENIOR (RULINGS
    2026-10-15c): the junior zone band ``[lo_j, hi_j]`` is clipped INTO the
    senior end-profile band ``[lo_s, hi_s]`` — where both hold, their
    intersection; where they conflict the end profile stands and the zone
    row yields (measured KBJC 12L, base: a zone floor 2.35 m over the end
    profile's ceiling and the clamp took the midpoint, +0.88–1.09 m in 3 m
    beyond the blast pad against the FAA near-end rule).  An empty senior
    band (its own rows in conflict) is left to the midpoint rule."""
    lo = np.maximum(lo_s, np.minimum(lo_j, hi_s))
    hi = np.minimum(hi_s, np.maximum(hi_j, lo_s))
    return lo, hi


def zone_band_sides(base: _t.Any) -> list[int]:
    """Indices into ``base.one`` of the corridor rows this projection owns
    (:data:`CORRIDOR_RULINGS`)."""
    return [k for k, (_terms, _hi, row) in enumerate(base.one)
            if (row.source.generator,
                row.source.ruling.split(" (")[0].strip()) in CORRIDOR_RULINGS]


def foreign_hard_columns(base: _t.Any, owned: _t.Container[int]) -> np.ndarray:
    """§32 (4) PURITY OF A POST-SOLVE PROJECTION (Fable 2026-09-13; owner
    RULINGS 2026-09-13ac) — the columns a projection MAY NOT TOUCH.

    A post-solve projection is a CLAMP: it moves one column onto one row's
    bound with every other column frozen.  That is lawful exactly while the
    column carries no other row it has to answer for.  Where it does, the
    clamp answers its own row and MINTS the other's violation, and no later
    stage re-reads it — which is precisely how merged main shipped its worst
    hard row: ``project_zone_bands`` clamped v8276 and v8273 (a pad rim, 3 cm
    apart) into their own corridor bands INDEPENDENTLY, and the
    ``pad_slope_max`` ceiling between them opened to 0.1292 m where the solve
    had left 0.0271 m (13ac; the interventional arm ``--design-weight
    zone_projection=0`` reads 3 rows / 0.0271 m).

    So: a column is clampable only when EVERY hard row touching it is one of
    ``owned`` (the row indices into ``base.one`` this projection settles).  A
    column carrying a foreign hard row — a pad ceiling, a pavement ceiling, a
    runway row — is LEFT TO THE SOLVE, and the report names how many.  The
    test is stated once, here, so every projection that follows takes it.

    Returns a boolean mask over ``base.red.n_cols``.
    """
    red = base.red
    bad = np.zeros(int(red.n_cols), dtype=bool)
    if not red.n_cols:
        return bad
    col = red.col
    for k in base.hard:
        if k in owned:
            continue
        for v, _c in base.one[k][0]:
            c = int(col[v])
            if c >= 0:
                bad[c] = True
    return bad


def project_zone_bands(planar: PlanarMap, law: Law, base: _t.Any,
                       x: np.ndarray, *, verbose: bool = False
                       ) -> tuple[np.ndarray, ZoneClampReport]:
    """Clamp every adjacent-ground zone vertex into its own corridor band
    (§32 (1)).  Returns the clamped column vector and the report."""
    rep = ZoneClampReport()
    t0 = time.perf_counter()
    if not bool(design_law(law).zone_projection):
        rep.status = "off (law [design] zone_projection = false)"
        return x, rep
    red: _Reduction = base.red
    sides = zone_band_sides(base)
    if not sides or red.n_cols == 0:
        return x, rep

    # the GOVERNED vertices: a corridor row's ``follows`` and nothing else
    gov_v: set[int] = set()
    for k in sides:
        fv = getattr(base.one[k][2], "follows", None)
        if isinstance(fv, int):
            gov_v.add(int(fv))
        elif fv is not None:
            gov_v.update(int(v) for v in fv)
    rep.rows = len(sides)
    rep.vertices = len(gov_v)
    if not gov_v:
        return x, rep

    # COLUMN PURITY (the module comment): a column is clampable only when
    # every vertex mapped to it is governed.  Counted, not sampled.
    col = red.col
    total = np.bincount(col[col >= 0], minlength=red.n_cols)
    gov_arr = np.array(sorted(v for v in gov_v if col[v] >= 0), dtype=np.int64)
    rep.fixed_vertices = len(gov_v) - int(gov_arr.size)
    if not gov_arr.size:
        return x, rep
    # ``gov_v`` is a set, so one bincount over its columns already counts
    # DISTINCT governed vertices per column
    governed = np.bincount(col[gov_arr], minlength=red.n_cols)
    mixed = (governed > 0) & (governed != total)
    # §32 (4): and the column must carry no HARD row this projection does
    # not own (:func:`foreign_hard_columns`) — main's worst row was a pad
    # ceiling between two rim vertices clamped independently (13ac).
    foreign = foreign_hard_columns(base, set(sides))
    pure = (governed > 0) & ~mixed & ~foreign
    rep.columns = int(pure.sum())
    rep.impure_columns = int(mixed.sum())
    rep.hard_columns = int(((governed > 0) & ~mixed & foreign).sum())
    if not rep.columns:
        rep.status = "no pure column"
        return x, rep

    def zof(v: int) -> float:
        c = int(col[v])
        return float(x[c]) if c >= 0 else float(red.value[v])

    # THE END PROFILE IS SENIOR (RULINGS 2026-10-15c, the master's bug
    # (a)): a zone floor caps at the end profile's ceiling, never the reverse
    # (:func:`senior_band`)
    lo_j = np.full(red.n_cols, -np.inf)
    hi_j = np.full(red.n_cols, np.inf)
    lo_s = np.full(red.n_cols, -np.inf)
    hi_s = np.full(red.n_cols, np.inf)
    before = 0.0
    for k in sides:
        terms, bound, _row = base.one[k]
        senior = _row.source.ruling.split(" (")[0].strip() == END_PROFILE_HEAD
        lo, hi = (lo_s, hi_s) if senior else (lo_j, hi_j)
        val = 0.0
        for v, c_ in terms:
            val += c_ * zof(v)
        before = max(before, val - float(bound))
        # the row's coefficient on each PURE column it touches
        acc: dict[int, float] = {}
        rest = 0.0
        for v, c_ in terms:
            cc = int(col[v])
            if cc >= 0 and pure[cc]:
                acc[cc] = acc.get(cc, 0.0) + c_
            else:
                rest += c_ * zof(v)
        if len(acc) != 1:
            continue        # not a per-vertex band against fixed feet
        cc, a = next(iter(acc.items()))
        if abs(a) < 1e-12:
            continue
        b = (float(bound) - rest) / a
        if a > 0.0:
            hi[cc] = min(hi[cc], b)
        else:
            lo[cc] = max(lo[cc], b)
    rep.before_m = max(0.0, before)
    lo, hi = senior_band(lo_s, hi_s, lo_j, hi_j)

    bounded = np.isfinite(lo) | np.isfinite(hi)
    idx = np.flatnonzero(bounded)
    empty = (lo > hi) & np.isfinite(lo) & np.isfinite(hi)
    rep.conflicts = int(empty[idx].sum())
    out = x.copy()
    tgt = np.where(empty[idx], 0.5 * (lo[idx] + hi[idx]),
                   np.clip(x[idx], lo[idx], hi[idx]))
    move = np.abs(tgt - x[idx])
    rep.moved = int(np.count_nonzero(move > 1e-9))
    rep.max_move_m = float(np.max(move)) if move.size else 0.0
    out[idx] = tgt

    # the reading AFTER, over the same rows.  A row the projection OWNS is
    # one whose only clamped column carries a NON-empty band: its miss is 0
    # by construction, and the twin asserts it.
    def zof2(v: int) -> float:
        c = int(col[v])
        return float(out[c]) if c >= 0 else float(red.value[v])

    after = 0.0
    owned = 0.0
    for k in sides:
        terms, bound, _row = base.one[k]
        val = sum(c_ * zof2(v) for v, c_ in terms)
        m = val - float(bound)
        after = max(after, m)
        cc = {int(col[v]) for v, _c in terms
              if int(col[v]) >= 0 and bounded[int(col[v])]}
        if len(cc) == 1 and not empty[cc.pop()]:
            owned = max(owned, m)
    rep.after_m = max(0.0, after)
    rep.after_owned_m = max(0.0, owned)
    rep.status = "optimal"
    rep.ran = True
    rep.wall_s = time.perf_counter() - t0
    if verbose:
        print("    " + rep.line())
    return out, rep


def project_after_solve(planar: PlanarMap, law: Law, base: _t.Any,
                        x: np.ndarray, *,
                        stacked: tuple[sp.csr_matrix, np.ndarray] | None = None,
                        memo: dict | None = None,
                        verbose: bool = False, raw: tuple | None = None
                        ) -> tuple[np.ndarray, ProjectionReport, ZoneClampReport]:
    """THE TWO PROJECTIONS, in their one lawful order (§16 then §32).

    The runway family is settled first as a QP holding its hard rows
    exactly (:func:`project_runway`, RULINGS 2026-09-09y); the
    adjacent-ground corridor is then clamped per vertex against the feet
    that solve has just fixed (:func:`project_zone_bands`, RULINGS
    2026-09-12ag).  The order matters and the two are DISJOINT — a runway
    vertex carries no corridor row, so no clampable column holds one and
    the clamp cannot undo a certified runway row.

    They are called through ONE entry so ``solve/design`` states the
    phase in two lines: that module is AT the 1,000-line cap
    (``tests/auto_patch_v2/test_model.py``), and the place for this
    rationale is here, beside the code it describes.
    """
    x, rwy = project_runway(planar, law, base, x, stacked=stacked,
                            memo=memo, verbose=verbose, raw=raw)
    x, zone = project_zone_bands(planar, law, base, x, verbose=verbose)
    return x, rwy, zone
