"""The verifier's read of a :class:`GradedSurface` — the emitted rings in
the CENSUS'S OWN metre frame (mean-centred equirectangular, the v1
``check_grade._ll_to_m_factory``; ``R_EARTH`` is WGS84's semi-major axis)
so a v2 row and a v1 row of the same site carry the same ``site_m``, and
the row record with the v1 ``census.row_record`` keys so the two row
sets diff by (family, roles, site).

Everything here is DATA: rings with ``(x, y, z)`` per vertex, the
publication (sidecar) in metres, the instrument envelope per role from
``emit.instrument`` (the reader's forgiveness, never a solve budget).
"""
from __future__ import annotations

import dataclasses as _dc
import math
import typing as _t

from ..emit.surface import GradedSurface
from ..law import Law
from ..constraints.precedence import taxi_cap_for
from ..law.tables import is_rigid_role, role_cap, role_family, role_side
from ..model.frame import Frame
from ..model.planar import face_vertex_ids

__all__ = ["R_EARTH", "Shape", "Patch", "Row", "row", "noise_m", "metric_frame",
           "metric_points"]

R_EARTH = 6_378_137.0


def metric_frame(lat0: float, lon0: float
                 ) -> tuple[_t.Callable[[float, float], tuple[float, float]],
                            _t.Callable[[float, float], tuple[float, float]]]:
    """``(to_m(lat, lon), to_ll(x, y))`` in THE ENGINE'S OWN METRIC — the
    transverse-Mercator :class:`model.frame.Frame` the generators state
    their rows in, centred at the reader's origin.

    WHY A READER NEEDS IT (lane rwyzone15c, RULINGS 2026-10-15h).  The
    census frame above is a SPHERICAL equirectangular: against the
    ellipsoid its plan distances are off by 0.1-0.7 % (CYXY at 60.7 N
    reads a 128.34 m engine chord as 128.17 m).  A law priced by plan
    DISTANCE at its bound — the runway-end profile's chord, the fall
    stated at the vertex's own distance — then reads as a breach the
    generator never made.  A family whose bound is a function of distance
    reads in this frame; the row's points go back to the census frame
    for every join.  Plan distances are origin-independent to ~1e-8 at
    airport scale (tmerc scale error), so any nearby origin is the
    engine's distance."""
    to_xy, to_ll = Frame("", (float(lat0), float(lon0)), 11).transformers()
    return (lambda lat, lon: to_xy(lon, lat)), to_ll


def metric_points(lat0: float, lon0: float,
                  lls: _t.Sequence[tuple[float, float]]
                  ) -> list[tuple[float, float]]:
    """:func:`metric_frame`'s ``to_m`` over MANY ``(lat, lon)`` in one
    projection call — the same transform, vectorised (#772: the whole
    in-build verify reads in this frame, every vertex of the airport)."""
    if not lls:
        return []
    import numpy as _np
    from pyproj import Transformer
    crs = Frame("", (float(lat0), float(lon0)), 11).crs
    t = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    a = _np.asarray(lls, dtype=float)
    xs, ys = t.transform(a[:, 1], a[:, 0])
    return [(float(x), float(y)) for x, y in zip(xs, ys, strict=True)]


@_dc.dataclass(frozen=True)
class Shape:
    """One emitted ring (a face's outer ring, or a hole / breakline
    FEATURE way) with its vertices in the census frame."""

    key: int                     # face id (or -1 - k for features)
    role: str
    ref: str
    ids: tuple[int, ...]         # vertex ids, open
    xy: tuple[tuple[float, float], ...]
    z: tuple[float, ...]
    feature: str | None = None   # gap_interior_ring | crown_spine | structure_rim
    code_letter: str | None = None
    code_number: int | None = None
    single_poly: bool = False
    #: §37 (1): the TRANSVERSE binding of lateral contiguity
    #: (``o4_grade_law_cap_t``) — never the longitudinal cap
    law_cap: float | None = None
    #: §34 (9) THE PINCHED RAMP (owner RULINGS 2026-09-14ak; the census
    #: read RULED in 14am): this shape's within-shape LONGITUDINAL cap is
    #: LIFTED — "whatever grade the span requires is lawful" — and the
    #: value names the grade the pinched run was DESIGNED at.  Set only on
    #: the ramp faces of a pinched corridor (``pipeline/publication.
    #: lifted_caps``), never on a neighbour.
    lifted_cap: float | None = None
    #: a hole feature's host face id (``key`` of the shape it is cut from)
    host: int | None = None
    #: a ``structure_rim`` feature: a closed ring (True) or an open chain
    #: whose ends stand on the ramp's top corners (a U void)
    feature_closed: bool = True
    #: a face shape's HOLE rings (open vertex ids) — the face's own
    #: vertices, read by the per-vertex runway laws through ``vertex_ids``
    holes: tuple[tuple[int, ...], ...] = ()

    @property
    def closed_ring(self) -> tuple[tuple[float, float, float], ...]:
        return tuple((x, y, zz) for (x, y), zz in zip(self.xy, self.z))

    @property
    def vertex_ids(self) -> tuple[int, ...]:
        """THE face's vertex set — outer ring AND hole rings, each vertex
        once, through ``model.planar.face_vertex_ids`` (the generators'
        own ``View.face_vertices``; lane ``rwyholes``).  A law stated per
        VERTEX of a face (the runway crown, the transverse maximum) prices
        THESE; ``ids`` / ``xy`` / ``z`` remain the outer ring's CHORDS for
        the ring-pair readers.  Coordinates: ``Patch.xy`` / ``Patch.z``."""
        return tuple(face_vertex_ids(self.ids, self.holes))


@_dc.dataclass(frozen=True)
class Patch:
    """The whole emitted product in the census frame."""

    law: Law
    lat0: float
    lon0: float
    xy: dict[int, tuple[float, float]]
    z: dict[int, float]
    ll: dict[int, tuple[float, float]]
    shapes: tuple[Shape, ...]          # role-carrying rings
    features: tuple[Shape, ...]        # holes, crown spines
    publication: _t.Mapping[str, _t.Any]
    #: ``(to_m, to_ll)`` when this patch is read in :func:`metric_frame`
    #: (:meth:`in_metric_frame`); ``None`` — the census frame
    metric: _t.Any = _dc.field(default=None, compare=False)

    def in_metric_frame(self) -> "tuple[Patch, _t.Callable]":
        """``(patch, back)``: this patch with every coordinate in
        :func:`metric_frame`, and ``back(xy)`` taking one of its points to
        THIS patch's census frame (a vertex exactly; another point
        through lat/lon) — so a row's ``site_m`` joins as before.  A patch
        built in metres with no lat/lon (a synthetic twin) is its own
        metric: it comes back unchanged."""
        if (self.metric is not None or not self.ll
                or any(v not in self.ll for v in self.xy)):
            return self, (lambda pt: pt)
        fwd, inv = metric_frame(self.lat0, self.lon0)
        ids = list(self.ll)
        xy = dict(zip(ids, metric_points(self.lat0, self.lon0,
                                         [self.ll[v] for v in ids]),
                      strict=True))
        census = {xy[v]: self.xy[v] for v in xy if v in self.xy}
        # a row's ``site_m`` is rounded to 2 dp (``row``): a vertex read
        # back from it still lands exactly on the vertex
        census_2dp = {(round(k[0], 2), round(k[1], 2)): c
                      for k, c in census.items()}

        def back(pt):
            got = census.get(pt)
            if got is None:
                got = census_2dp.get((round(pt[0], 2), round(pt[1], 2)))
            if got is None and pt[0] == 0.0 and pt[1] == 0.0:
                got = (0.0, 0.0)          # the site-less sentinel stays
            return got if got is not None else self.to_m(*inv(*pt))

        def move(sh: Shape) -> Shape:
            return _dc.replace(sh, xy=tuple(xy[i] for i in sh.ids))
        return (_dc.replace(self, xy=xy, shapes=tuple(map(move, self.shapes)),
                            features=tuple(map(move, self.features)),
                            metric=(fwd, inv)), back)

    def to_m(self, lat: float, lon: float) -> tuple[float, float]:
        if self.metric is not None:
            return self.metric[0](lat, lon)
        cos0 = math.cos(math.radians(self.lat0))
        return (math.radians(lon - self.lon0) * R_EARTH * cos0,
                math.radians(lat - self.lat0) * R_EARTH)

    def to_ll(self, x: float, y: float) -> tuple[float, float]:
        """THE INVERSE of :meth:`to_m` — the one place this layer turns a
        census-frame metre point back into lat/lon.  A family whose row site
        is a DERIVED point rather than a vertex (an overlap's representative
        point, a projection foot) needs it to stamp the row's own ``lat`` /
        ``lon``: #106/#107 was 20 families leaving them unset and falling
        through to the ring CENTROID."""
        if self.metric is not None:
            return self.metric[1](x, y)
        cos0 = math.cos(math.radians(self.lat0))
        return (self.lat0 + math.degrees(y / R_EARTH),
                self.lon0 + math.degrees(x / (R_EARTH * cos0)))

    def cap(self, sh: Shape) -> float | None:
        """The within-shape LONGITUDINAL cap the census judges at — the
        role's own.  §37 (1) (RULINGS 2026-09-13q item 5): the
        lateral-contiguity cap no longer enters here; it binds the
        TRANSVERSE cap only (:meth:`cap_t`).

        §34 (9) THE PINCHED RAMP (owner RULINGS 2026-09-14ak/14am) is read
        through :meth:`lifted`, NOT by returning ``None`` here.  A
        consumer census of this method (30l) found three readers for which
        ``None`` means something else entirely: ``verify/strips.
        _pavement_ids`` reads "a shape with a cap" as THE PAVEMENT
        population, ``verify/steps`` skips a shape with no cap from
        ``cross_shape`` / ``vertex_to_edge`` / ``mid_edge`` altogether, and
        its ``cap = min(ca, cb)`` would take a lifted value as the pair's
        law.  Lifting here would have deleted the ramp from three families
        that §34 (9) says nothing about.

        §50.1 (4) THE PUBLISHED-SIDE ACCESSOR of the runway's yielded cap
        (owner RULINGS 2026-09-18d (3)): for a RUNWAY-FAMILY shape the cap
        is ``max(role cap, publication["runway_caps"][ref].cap)`` — a
        crossing takes the max over its refs.  NOT ``None`` and NOT
        ``lifted``, for exactly the reasons above; ``cap_t`` takes
        ``min(transverse, longitudinal)``, so a LOOSER longitudinal never
        tightens it and its value is unchanged."""
        rc = role_cap(self.law, sh.role, sh.code_number, sh.code_letter)
        if rc is None:
            return None
        got = self._runway_cap(sh)
        if got is None:
            # 30ah (1) TAXIWAYS YIELD WITH THEIR RUNWAY: a tied taxi-family
            # shape reads its published yielded cap through THE reader
            return taxi_cap_for(rc.longitudinal, self.taxi_yield(sh))
        return max(rc.longitudinal, got)

    def taxi_yield(self, sh: Shape) -> float | None:
        """30ah (1) (owner RULINGS 2026-09-30ah (1), issue #135): the
        published YIELDED cap of a taxi-family shape tied to a yielded
        runway (sidecar ``taxi_yield_caps``, keyed by shapeID), or
        ``None`` — no key, no record, or a shape of another family."""
        by = self.__dict__.get("_taxi_yield_by_shape")
        if by is None:
            by = {int(r["shape"]): float(r["cap"])
                  for r in (self.publication.get("taxi_yield_caps") or ())
                  if isinstance(r, dict) and r.get("shape") is not None
                  and r.get("cap") is not None}
            object.__setattr__(self, "_taxi_yield_by_shape", by)
        if not by or (role_family(self.law, sh.role) != "taxi"
                      and sh.role != "apron"):       # 2026-10-10j: a tied apron
            return None
        return by.get(sh.key)

    def taxi_axis(self, sh: Shape) -> tuple[float, ...] | None:
        """Owner RULINGS 2026-12-01h (1): the runway axes a tied APRON
        shape is priced on (sidecar ``taxi_yield_caps[].axis``, ``(ux, uy,
        cross, ceiling)``, ``constraints/apron_axis``), or ``None``."""
        by = self.__dict__.get("_taxi_axis_by_shape")
        if by is None:
            by = {int(r["shape"]): tuple(float(q) for q in r["axis"])
                  for r in (self.publication.get("taxi_yield_caps") or ())
                  if isinstance(r, dict) and r.get("shape") is not None
                  and r.get("axis")}
            object.__setattr__(self, "_taxi_axis_by_shape", by)
        return by.get(sh.key) if sh.role == "apron" else None

    def runway_curve_k(self, ref: str) -> float | None:
        """RULINGS 2026-10-26n THE PUBLISHED-SIDE ACCESSOR of a steep
        runway's yielded vertical-curve K (``runway_caps[].curve_k_m``), or
        ``None``; a crossing (``"A+B"``) reads the loosest."""
        recs = self.publication.get("runway_caps") or ()
        want = set(str(ref).split("+"))
        ks = [float(r["curve_k_m"]) for r in recs
              if isinstance(r, dict) and r.get("ref") in want
              and r.get("curve_k_m") is not None]
        return min(ks) if ks else None

    def runway_yield_cap(self, ref: str) -> float | None:
        """RULINGS 2026-10-30d THE PUBLISHED-SIDE ACCESSOR of a runway's
        YIELDED longitudinal cap (``runway_caps[].cap`` with ``yielded``),
        or ``None``; a crossing (``"A+B"``) reads the loosest."""
        recs = self.publication.get("runway_caps") or ()
        want = set(str(ref).split("+"))
        vals = [float(r["cap"]) for r in recs
                if isinstance(r, dict) and r.get("ref") in want
                and r.get("yielded") and r.get("cap") is not None]
        return max(vals) if vals else None

    def _runway_cap(self, sh: Shape) -> float | None:
        """§50.1 (4): the published EFFECTIVE cap of a runway-family
        shape (``runway_caps``, the MAX over a crossing's refs), or
        ``None`` — no key, no record, or a shape of another family."""
        recs = self.publication.get("runway_caps") or ()
        if not recs or role_family(self.law, sh.role) != "runway":
            return None
        want = set(sh.ref.split("+")) if "+" in sh.ref else {sh.ref}
        vals = [float(r["cap"]) for r in recs
                if isinstance(r, dict) and r.get("ref") in want
                and r.get("cap") is not None]
        return max(vals) if vals else None

    def lifted(self, sh: Shape) -> float | None:
        """§34 (9): the DESIGNED grade of this shape's pinched run when its
        within-shape LONGITUDINAL cap is LIFTED, else ``None``.

        The LIFT is the presence, not the value — the ruling is "whatever
        grade the span requires is lawful", and the requirement is not the
        axis average the value names (OTHH's ``route7`` pinch: 5.1 m of
        axis at 36.98 %, a 1.12 m ring chord at 85.8 %).  The value rides
        so a report can name the design; :mod:`verify.within` prices
        nothing from it."""
        return sh.lifted_cap

    def cap_t(self, sh: Shape) -> float | None:
        """The TRANSVERSE cap: the role's, tightened by the shape's
        lateral-contiguity binding (§37 (1))."""
        rc = role_cap(self.law, sh.role, sh.code_number, sh.code_letter)
        if rc is None:
            return None
        c = min(rc.transverse, rc.longitudinal)
        if sh.law_cap is not None:
            c = min(c, sh.law_cap)
        return c

    def side(self, role: str) -> str:
        return role_side(self.law, role)

    def is_rigid(self, role: str) -> bool:
        return is_rigid_role(self.law, role)

    @classmethod
    def of(cls, surface: GradedSurface, law: Law,
           publication: _t.Mapping[str, _t.Any] | None = None,
           law_caps: _t.Mapping[int, float] | None = None,
           lifted_caps: _t.Mapping[int, float] | None = None) -> "Patch":
        verts = surface.vertices
        lat0 = sum(v.ll[0] for v in verts) / max(1, len(verts))
        lon0 = sum(v.ll[1] for v in verts) / max(1, len(verts))
        cos0 = math.cos(math.radians(lat0))

        def to_m(lat: float, lon: float) -> tuple[float, float]:
            return (math.radians(lon - lon0) * R_EARTH * cos0,
                    math.radians(lat - lat0) * R_EARTH)

        xy = {v.id: to_m(*v.ll) for v in verts}
        z = {v.id: v.z for v in verts}
        ll = {v.id: v.ll for v in verts}
        shapes: list[Shape] = []
        feats: list[Shape] = []
        k = 0
        for f in surface.faces:
            shapes.append(Shape(f.id, f.role, f.ref, tuple(f.ring),
                                tuple(xy[i] for i in f.ring),
                                tuple(z[i] for i in f.ring), None,
                                f.code_letter, f.code_number,
                                f.role == "runway",
                                (law_caps or {}).get(f.id),
                                (lifted_caps or {}).get(f.id),
                                holes=tuple(tuple(h) for h in f.holes)))
            for h in f.holes:
                k += 1
                feats.append(Shape(-k, "", f.ref, tuple(h),
                                   tuple(xy[i] for i in h), tuple(z[i] for i in h),
                                   "gap_interior_ring", host=f.id))
        for b in surface.breaklines:
            if b.kind == "runway_profile" and len(b.vertices) >= 2:
                k += 1
                feats.append(Shape(-k, "", b.ref, tuple(b.vertices),
                                   tuple(xy[i] for i in b.vertices),
                                   tuple(z[i] for i in b.vertices), "crown_spine"))
            elif b.kind == "structure_rim" and len(b.vertices) >= 3:
                # the at-grade rim of a structure's void (2026-09-06b):
                # the ring open (its closing vertex dropped), the ref the
                # structure's (``tunnel_wall`` / ``basin_wall:<k>``)
                k += 1
                closed = b.vertices[0] == b.vertices[-1]
                ids = b.vertices[:-1] if closed else b.vertices
                feats.append(Shape(-k, "", b.ref.split("@")[0], tuple(ids),
                                   tuple(xy[i] for i in ids), tuple(z[i] for i in ids),
                                   "structure_rim", feature_closed=closed))
        return cls(law, lat0, lon0, xy, z, ll, tuple(shapes), tuple(feats),
                   dict(publication or {}))


Row = dict[str, _t.Any]


def row(family: str, roles: _t.Sequence[str], side: str, magnitude_m: float,
        grade_pct: float | None, cap_pct: float | None, distance_m: float | None,
        a: tuple[float, float] | None, b: tuple[float, float] | None,
        way_a: object, way_b: object, out_of_scope: str | None = None,
        lat: float | None = None, lon: float | None = None) -> Row:
    """One row in the v1 ``census.row_record`` shape."""
    return {
        "family": family, "roles": "|".join(sorted(roles)), "side": side,
        "magnitude_m": round(float(magnitude_m), 4),
        "grade_pct": None if grade_pct is None else round(float(grade_pct), 4),
        "cap_pct": None if cap_pct is None else round(float(cap_pct), 4),
        "distance_m": None if distance_m is None else round(float(distance_m), 3),
        "site_m": None if a is None or b is None else
        [[round(a[0], 2), round(a[1], 2)], [round(b[0], 2), round(b[1], 2)]],
        "lat": lat, "lon": lon, "way_a": way_a, "way_b": way_b,
        "out_of_scope": out_of_scope,
    }


def noise_m(law: Law, role: str) -> float:
    """The census's per-pair quantisation envelope for ``role``
    (``emit.instrument``): coarse on the weld-hub roles."""
    ins = law.tables.emit.instrument
    if role in ins.coarse_noise_roles:
        return ins.coarse_noise_m
    return ins.rounding_noise_m


def pair_side(p: Patch, ra: str, rb: str) -> str:
    sa, sb = p.side(ra), p.side(rb)
    if sa == sb:
        return sa
    return "mixed"
