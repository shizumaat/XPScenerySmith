"""THE PLAN BOXES, AND THE GROUND UNDER THEM (spec
``object-placement-spec.md`` §14 (3) / §15 (1) / §16 (2)/(3) / §16b).

The geometry the carrier law and its censuses both measure on: a body's
plan box and its bounded FOOTPRINT, the overlap that says what stands
over what, the FILL that says whether a body is a solid at all, and the
design surface read under a body or under its own feet.  ONE
implementation, because a relation measured on one geometry by the law
and another by the instrument counts the disagreement rather than the
defect (CLAUDE.md, the census-wrapper defect).

This lives apart from ``placement_carrier`` for the 1,000-line law and
for nothing else.
"""
from __future__ import annotations

import typing as _t

from . import anchor_rule as _ar

__all__ = ["hull_of", "box_of", "overlap", "overlap_m2", "box_area_m2",
           "box_gap_m", "fill_of", "foot_boxes", "parts_overlap",
           "ground_at_box", "ground_samples", "ground_under", "contact_ground",
           "foot_box_index", "CONTACT_PTS_MAX",
           "anchor_ground_off", "stands_over_rank", "FOOT_BOXES_MAX", "group_at_zero", "senior_of",
           "any_gap_within",
           "GROUND_OFF_FEET_MAX",
           "GradedRoles", "graded_roles_from_doc"]


# ── plan boxes ───────────────────────────────────────────────────────────

def hull_of(boxes: _t.Iterable[tuple[float, float, float, float]]
            ) -> tuple[float, float, float, float] | None:
    """The bounding box of ``boxes``, or ``None`` when there are none."""
    bs = list(boxes)
    if not bs:
        return None
    return (min(b[0] for b in bs), min(b[1] for b in bs),
            max(b[2] for b in bs), max(b[3] for b in bs))


def box_of(feet: _t.Sequence[tuple[float, float, float]],
           parts: _t.Sequence[_t.Any]) -> tuple[float, float, float, float]:
    """A body's PLAN box ``(lat0, lon0, lat1, lon1)`` — from its own feet
    when it has them (a SEGMENT's box is its segment's, not its parent
    line's), else from its parts' boxes."""
    if feet:
        las = [f[0] for f in feet]
        los = [f[1] for f in feet]
        return (min(las), min(los), max(las), max(los))
    return (min(p.box[0] for p in parts), min(p.box[1] for p in parts),
            max(p.box[2] for p in parts), max(p.box[3] for p in parts))


def overlap(a: tuple[float, float, float, float],
            b: tuple[float, float, float, float]) -> float:
    """The plan overlap AREA of two boxes in square degrees (a monotone
    stand-in for square metres inside one placement)."""
    dla = min(a[2], b[2]) - max(a[0], b[0])
    dlo = min(a[3], b[3]) - max(a[1], b[1])
    return dla * dlo if dla > 0.0 and dlo > 0.0 else 0.0


def box_gap_m(a: tuple[float, float, float, float] | None,
              b: tuple[float, float, float, float] | None) -> float:
    """§16b (1): the PLAN GAP between two boxes in metres — 0 where they
    touch or overlap.  What "contiguous in plan" is measured with: §9
    joined bodies by zero AGREEMENT alone, and a sign 1,590 m from the
    sign whose zero it took is not one object with it (11ap item 2)."""
    if not a or not b:
        return 0.0
    ml, mo = _ar._m_per_deg(0.5 * (a[0] + a[2]))
    dla = max(0.0, max(a[0] - b[2], b[0] - a[2])) * ml
    dlo = max(0.0, max(a[1] - b[3], b[1] - a[3])) * mo
    return (dla * dla + dlo * dlo) ** 0.5


def any_gap_within(a: tuple[float, float, float, float] | None,
                   others: _t.Iterable[tuple[float, float, float, float] | None],
                   reach_m: float) -> bool:
    """``any(box_gap_m(a, b) <= reach_m for b in others)`` with ``a``'s
    metres per degree read once — the same arithmetic, term for term, so
    the same answer (#412: the contiguity screens ask it millions of times
    per airport with one ``a``)."""
    if not a:
        return any(0.0 <= reach_m for _b in others)
    ml, mo = _ar._m_per_deg(0.5 * (a[0] + a[2]))
    a0, a1, a2, a3 = a
    for b in others:
        if not b:
            if 0.0 <= reach_m:
                return True
            continue
        dla = max(0.0, max(a0 - b[2], b[0] - a2)) * ml
        dlo = max(0.0, max(a1 - b[3], b[1] - a3)) * mo
        if (dla * dla + dlo * dlo) ** 0.5 <= reach_m:
            return True
    return False


def box_area_m2(b: tuple[float, float, float, float]) -> float:
    """One plan box's area in square metres."""
    ml, mo = _ar._m_per_deg(0.5 * (b[0] + b[2]))
    return max(0.0, (b[2] - b[0]) * ml) * max(0.0, (b[3] - b[1]) * mo)


def fill_of(box: tuple[float, float, float, float] | None,
            part_boxes: _t.Sequence[tuple[float, float, float, float]]) -> float:
    """§16 (3): the FOOTPRINT FILL of a body — the area its PART boxes
    cover over the area of its own plan box, capped at 1.

    This is what separates a SOLID from a line: a wall ring or a building
    fills 0.3-1.0 of its box, while a 2 km fence segment, a grass strip
    and a taxi sign fill a few thousandths of theirs.  Overlapping parts
    are counted twice, which can only push a candidate ABOVE the bar —
    the test is a floor, so the error is on the side of admitting a
    genuine solid, never of admitting a line."""
    if not box or not part_boxes:
        return 0.0
    area = box_area_m2(box)
    if area <= 0.0:
        return 1.0                      # a degenerate box is its own fill
    return min(1.0, sum(box_area_m2(b) for b in part_boxes) / area)


#: §16 (3): how many PART boxes stand for a body's footprint in the
#: stands-over relation — its largest, by area.  The law and the census
#: read the SAME bounded set (the plan publishes it per body), because a
#: relation measured on one geometry by the law and another by the
#: instrument counts the disagreement rather than the defect; and a plan
#: carrying every part box of every body (LEMD: 29,402 parts) doubles its
#: own size for a refinement the tail of the list never changes.
FOOT_BOXES_MAX = 8


def foot_box_index(part_boxes: _t.Sequence[tuple[float, float, float, float]],
                   cap: int = FOOT_BOXES_MAX) -> tuple[int, ...]:
    """WHICH of ``part_boxes`` :func:`foot_boxes` keeps — so a parallel
    per-part reading (§16c (4)'s part TOPS) is selected the same way."""
    bs = list(part_boxes)
    if len(bs) <= cap:
        return tuple(range(len(bs)))
    keep = sorted(range(len(bs)), key=lambda i: -box_area_m2(bs[i]))[:cap]
    return tuple(sorted(keep))


def foot_boxes(part_boxes: _t.Sequence[tuple[float, float, float, float]],
               cap: int = FOOT_BOXES_MAX
               ) -> tuple[tuple[float, float, float, float], ...]:
    """The ``cap`` largest of ``part_boxes`` (:data:`FOOT_BOXES_MAX`), in
    the order given — a body's footprint, bounded."""
    bs = list(part_boxes)
    return tuple(bs[i] for i in foot_box_index(bs, cap))


def parts_overlap(a: _t.Sequence[tuple[float, float, float, float]],
                  b: _t.Sequence[tuple[float, float, float, float]]) -> float:
    """§16 (3): STANDS-OVER IS PARTS-HULL OVERLAP, not box overlap — the
    overlap of the two bodies' PART boxes, summed pairwise (square
    degrees, the same monotone unit :func:`overlap` speaks).

    A body's hull box is a crude proxy for its footprint: LEMD's
    ``LEMDzaun__b5``, a fence segment, has a box that CONTAINS the garage
    roof and a footprint that touches none of it (11ai (C)).  Pairwise
    summation double-counts parts that overlap each other, which can only
    raise a candidate that genuinely stands under the body."""
    return sum(overlap(p, q) for p in a for q in b)


def ground_at_box(surface: _t.Callable[[float, float], "float | None"],
                  box: tuple[float, float, float, float] | None) -> float | None:
    """§16 (2)/(3): THE GROUND UNDER A BODY'S OWN GEOMETRY — the design
    surface at the centre of the body's plan box, else at whichever of
    its corners reads.  ONE point, read the same way by the law (which
    refuses a carrier standing far from it) and by the census (which
    prints ``zero - ground_under_geometry``); a second rule here would be
    the census-wrapper defect."""
    if not box or surface is None:
        return None
    pts = [(0.5 * (box[0] + box[2]), 0.5 * (box[1] + box[3])),
           (box[0], box[1]), (box[0], box[3]), (box[2], box[1]), (box[2], box[3])]
    for la, lo in pts:
        z = surface(la, lo)
        if z is not None:
            return float(z)
    return None


def ground_samples(surface: _t.Callable[[float, float], "float | None"],
                   boxes: _t.Sequence[tuple[float, float, float, float]] = (),
                   box: tuple[float, float, float, float] | None = None
                   ) -> list[float]:
    """§16 (2): the design surface UNDER A BODY'S OWN GEOMETRY, sampled at
    the centre of each of its FOOTPRINT boxes (``foot_boxes``) — else, for
    a body that publishes none, at the centre and corners of its plan box.

    A body's box centre is not its geometry: an L-shaped terminal's centre
    stands in the yard between its wings, and a re-cut roof's centre can
    fall on the taxiway 8 m below it.  The parts are where the body
    actually is.  ONE sampler, read the same way by the law (which refuses
    a carrier standing far from this ground) and by the census."""
    if surface is None:
        return []
    pts: list[tuple[float, float]] = [(0.5 * (b[0] + b[2]), 0.5 * (b[1] + b[3]))
                                      for b in boxes]
    if not pts and box:
        pts = [(0.5 * (box[0] + box[2]), 0.5 * (box[1] + box[3])),
               (box[0], box[1]), (box[0], box[3]), (box[2], box[1]), (box[2], box[3])]
    out = []
    for la, lo in pts:
        z = surface(la, lo)
        if z is not None:
            out.append(float(z))
    return out


def ground_under(surface: _t.Callable[[float, float], "float | None"],
                 boxes: _t.Sequence[tuple[float, float, float, float]] = (),
                 box: tuple[float, float, float, float] | None = None
                 ) -> float | None:
    """THE ground under a body: the MEDIAN of :func:`ground_samples` (a
    median, because one part hanging over a ditch is not the ground the
    body stands on).  ``None`` where nothing reads."""
    zs = sorted(ground_samples(surface, boxes, box))
    return None if not zs else zs[len(zs) // 2]


#: §16a (2): how many of a body's own FEET the mis-anchoring test reads.
#: A terminal publishes 132 of them and the answer is a MEDIAN; the
#: sampling resolution costs nothing the reading needs (LEMD publishes
#: 82k feet over the airport, and reading every one of them put 0.6 s in
#: the plan stage for a number that did not move).
GROUND_OFF_FEET_MAX = 32


def anchor_ground_off(anchor: _ar.Anchor,
                      feet: _t.Sequence[tuple[float, float, float]],
                      surface: _t.Callable[[float, float], "float | None"]
                      ) -> float | None:
    """§16a (2): IS THIS BODY MIS-ANCHORED — how far its own zero stands
    from the ground under its OWN FEET.

    The ground under a foot is not the surface there: the foot stands at
    its own authored height ``y`` above the body's zero plane, so what
    the ground under it SAYS the body's zero is, is
    ``surface(foot) - y_foot``.  (§7's float per foot is exactly this
    minus the body's zero.)  Reading the raw surface instead makes every
    building on a slope look mis-anchored — measured at LEMD: 313 of the
    airport's footed bodies refused as carriers, and the roofs over them
    then rode whatever came next, 49 of them more than 0.5 m off the
    walls they stand on.

    The MEDIAN over the feet, because one foot hanging over a ditch is
    not the body's anchoring.  ``None`` where nothing reads: no reading
    is no evidence that the body is wrong."""
    if anchor.surface_z is None or not feet:
        return None
    zero = float(anchor.surface_z) - float(anchor.y_zero)
    step = max(1, len(feet) // GROUND_OFF_FEET_MAX)
    zs = []
    for f in feet[::step]:
        z = surface(f[0], f[1])
        if z is not None:
            zs.append(float(z) - float(f[2]))
    if not zs:
        return None
    zs.sort()
    return abs(zs[len(zs) // 2] - zero)


def stands_over_rank(box: tuple[float, float, float, float],
                     other: tuple[float, float, float, float],
                     boxes: _t.Sequence[tuple[float, float, float, float]] = (),
                     other_boxes: _t.Sequence[tuple[float, float, float, float]] = (),
                     ) -> tuple[float, float]:
    """The ranking key for "does this body stand over that one" — the
    plan OVERLAP first, the tighter box second.

    The second half is not decoration.  A body wholly inside several
    large boxes ties on overlap at its own area, and LEMD has plenty of
    them: a 4.5 km grass line segment's station box and a taxi-sign
    body's box both contain the whole T4S roof, so the winner was
    whichever the enumeration reached first — and the law and the census
    enumerate in different orders, which made 11 bodies "float" on
    nothing but that.  Of two bodies that both cover this one, the
    SMALLER is what it stands on.

    §16 (3): where both bodies' PART boxes are given the overlap is
    measured between those (:func:`parts_overlap`) — the hull boxes then
    serve only as the cheap reject, because two hulls that miss cannot
    have a part pair that meets."""
    ov = overlap(box, other)
    if ov <= 0.0:
        return (0.0, 0.0)
    if boxes and other_boxes:
        ov = parts_overlap(boxes, other_boxes)
        if ov <= 0.0:
            return (0.0, 0.0)
    return (ov, -abs((other[2] - other[0]) * (other[3] - other[1])))


def overlap_m2(a: tuple[float, float, float, float],
               b: tuple[float, float, float, float]) -> float:
    """:func:`overlap` in SQUARE METRES — square degrees are a monotone
    stand-in for the comparison, but the REPORT says how much of one
    body stands over the other, and that is read in metres."""
    ov = overlap(a, b)
    if ov <= 0.0:
        return 0.0
    ml, mo = _ar._m_per_deg(0.5 * (a[0] + a[2]))
    return ov * ml * mo




#: §16c (2): how many CONTACT samples bound one fallback.  A sampling
#: resolution, not a law: the answer is a median.
CONTACT_PTS_MAX = 64


def contact_ground(surface: _t.Callable[[float, float], "float | None"],
                   raw: _t.Sequence[_t.Any], grp: _t.Sequence[int],
                   gboxes: _t.Sequence[tuple[float, float, float, float]],
                   box: tuple[float, float, float, float] | None,
                   cands: _t.Sequence[_t.Any] = ()) -> float | None:
    """§16c (2): THE GROUND UNDER THE PIECE'S CONTACT — never the median
    of its whole footprint.

    §16b (3) bounds a FALLBACK carrier by the ground under the carried
    piece, and read as the median of the piece's footprint that ground is
    whatever happens to lie under the middle of it: LEMD's `green-STRT4`
    approach deck is a kilometre long, its median ground is the UNDERPASS
    FLOOR, and the parking garage across the road passed the test at
    611.5 while the deck's own piers stand at 626 (RULINGS 2026-09-12d).

    What bounds the piece is where it TOUCHES:

    1. the piece's own ground FEET, where it has any;
    2. else where it stands over a FOOTED body of the unit — the plan
       intersections of its footprint with those bodies' own footprints,
       which is where its supports meet the ground.  Every footed
       candidate counts here, including the ones §16 (3) refuses to let
       CARRY (a pier, a Y-strut, a column: too thin to carry a zero, and
       exactly the thing a deck rests on);
    3. else the median of its footprint, §16b (3)'s own reading — no
       contact is no evidence, and the bound must still exist.

    The MEDIAN of whichever set answers first."""
    if surface is None:
        return None
    feet = [f for i in grp for f in (raw[i][3] or ())
            if not raw[i][4]] if raw else []
    if feet:
        zs = sorted(z for z in (surface(f[0], f[1]) for f in feet)
                    if z is not None)
        if zs:
            return float(zs[len(zs) // 2])
    # BOUNDED: the piece's own footprint boxes (at most
    # :data:`FOOT_BOXES_MAX`) against the candidates whose HULL box the
    # piece meets at all, and at most :data:`CONTACT_PTS_MAX` samples —
    # the unbounded form was 154 M box comparisons and two thirds of the
    # LEMD plan stage, for a MEDIAN that does not move.
    gbs = foot_boxes(gboxes)
    pts: list[tuple[float, float]] = []
    for c in cands:
        cbox = getattr(c, "box", None)
        if cbox is not None and box is not None and (
                cbox[2] < box[0] or cbox[0] > box[2]
                or cbox[3] < box[1] or cbox[1] > box[3]):
            continue
        for cb in getattr(c, "part_boxes", ()) or ():
            for gb in gbs:
                la0, lo0 = max(cb[0], gb[0]), max(cb[1], gb[1])
                la1, lo1 = min(cb[2], gb[2]), min(cb[3], gb[3])
                if la0 <= la1 and lo0 <= lo1:
                    pts.append((0.5 * (la0 + la1), 0.5 * (lo0 + lo1)))
        if len(pts) >= CONTACT_PTS_MAX:
            break
    if pts:
        zs = sorted(z for z in (surface(la, lo) for la, lo in pts)
                    if z is not None)
        if zs:
            return float(zs[len(zs) // 2])
    return ground_under(surface, foot_boxes(gboxes), box)


# ── §17: THE FACE ROLE UNDER A POINT (owner RULINGS 2026-09-12am (2)) ────
#
# The object stage could not read MOTION because it could not answer one
# question: WHAT IS THE GRADED FACE UNDER THIS FOOT?  ``surface(lat, lon)``
# gives the height and nothing else, and §31 (1)'s motion threshold is
# owed only where the aircraft ROLLS — an apron, a taxiway, a runway.
# This is that reading, and it is a SIBLING of the surface sampler, not a
# second parser: both are built from the ONE parsed ``<ICAO>.graded.json``
# document the caller already holds (``placement_plan.pads_rims_from_
# graded_doc`` reads its ``building`` faces out of the same dict), and
# nothing here opens a file.

#: A ring is stored as its ``(lat, lon)`` vertices, closed implicitly.
_Ring = _t.Tuple[_t.Tuple[float, float], ...]


class GradedRoles:
    """The graded surface's FACE ROLE at a point, senior face first.

    Faces OVERLAP — LEMD's T4S pad ``building12`` sits inside apron
    ``pav12``, and a point in both is owned by the SENIOR of the two
    (``precedence.toml``'s authority order, the same answer 12ak's
    ``row_roles`` gives a shared vertex).  The seniority is injected as
    ``rank(role) -> int`` (``law.tables.authority_rank``) so no order is
    written here.

    The index is the faces' bounding boxes as numpy arrays: a query
    batch is masked against all of them at once and the ray cast then
    runs only over the points a face's box admits.  Not a quadtree — at
    airport scale (LEMD 1,015 faces) the box mask is one vector op and
    the cast is what costs, and the cast cannot be avoided."""

    def __init__(self, faces: _t.Sequence[tuple], rank=None) -> None:
        import numpy as _np
        self._np = _np
        self.faces = tuple(faces)
        self.rank = rank
        self._ranks = _np.asarray(
            [0 if rank is None else int(rank(f[0])) for f in self.faces],
            dtype=_np.int32)
        if self.faces:
            self._box = _np.asarray(
                [[min(p[0] for p in f[2]), min(p[1] for p in f[2]),
                  max(p[0] for p in f[2]), max(p[1] for p in f[2])]
                 for f in self.faces], dtype=float)
        else:
            self._box = _np.zeros((0, 4), dtype=float)
        # THE GRID (55 m cells over the faces' own extent): a body asks
        # for the role under its handful of feet, and without it every
        # such call walks the 1,015 faces whose BOX might contain them —
        # a runway's box is 4 km long and diagonal, so half the airport
        # is "near" everything.  Cells hold face ids by BOX, which is
        # still a filter and not an answer; the ray cast decides.
        self._cell = 5e-4
        self._grid: dict[tuple[int, int], list[int]] = {}
        for k, b in enumerate(self._box):
            for ci in range(int(b[0] // self._cell), int(b[2] // self._cell) + 1):
                for cj in range(int(b[1] // self._cell),
                                int(b[3] // self._cell) + 1):
                    self._grid.setdefault((ci, cj), []).append(k)

    def _near(self, lat, lon):
        """The face ids whose box may hold any point of this batch."""
        np = self._np
        c = self._cell
        i0, i1 = int(lat.min() // c), int(lat.max() // c)
        j0, j1 = int(lon.min() // c), int(lon.max() // c)
        if (i1 - i0 + 1) * (j1 - j0 + 1) > 4096:      # a batch spanning the
            bx = self._box                            # whole field: the box
            return np.nonzero((bx[:, 0] <= lat.max())  # filter is cheaper
                              & (bx[:, 2] >= lat.min())
                              & (bx[:, 1] <= lon.max())
                              & (bx[:, 3] >= lon.min()))[0]
        out: set[int] = set()
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                out.update(self._grid.get((i, j), ()))
        return sorted(out)

    # the ray cast, over MANY points at once
    def _inside(self, ring: _Ring, lat, lon):
        np = self._np
        r = np.asarray(ring, dtype=float)
        a_la, a_lo = r[:, 0], r[:, 1]
        b_la, b_lo = np.roll(a_la, 1), np.roll(a_lo, 1)
        keep = a_la != b_la
        a_la, a_lo = a_la[keep], a_lo[keep]
        b_la, b_lo = b_la[keep], b_lo[keep]
        inside = np.zeros(lat.shape, dtype=bool)
        # chunked so an edge-by-point matrix never grows without bound
        step = max(1, int(4_000_000 // max(1, a_la.size)))
        for i in range(0, lat.size, step):
            la = lat[i:i + step][None, :]
            lo = lon[i:i + step][None, :]
            cross = (a_la[:, None] > la) != (b_la[:, None] > la)
            x = (a_lo[:, None] + (la - a_la[:, None])
                 * ((b_lo - a_lo) / (b_la - a_la))[:, None])
            inside[i:i + step] = (cross & (lo < x)).sum(axis=0) % 2 == 1
        return inside

    def roles_many(self, las: _t.Sequence[float], los: _t.Sequence[float]
                   ) -> list["str | None"]:
        """The senior face role under each point; ``None`` on no face."""
        np = self._np
        lat = np.asarray(las, dtype=float)
        lon = np.asarray(los, dtype=float)
        out: list[str | None] = [None] * lat.size
        if not self.faces or lat.size == 0:
            return out
        best = np.full(lat.size, 1 << 30, dtype=np.int64)
        # THE INDEX, both ways round: the QUERY's own box cuts the face
        # list before the loop runs at all.  A body's feet are a handful
        # of points inside one apron, and the anchor rule asks this once
        # per body (LEMD 11k bodies) — walking 1,015 faces per call was
        # 33 s of the plan stage; walking the two the box admits is 50 us.
        bx = self._box
        near = self._near(lat, lon)
        for k in near:
            role, _ref, ring, holes = self.faces[int(k)]
            rk = int(self._ranks[k])
            b = bx[k]
            cand = np.nonzero((lat >= b[0]) & (lat <= b[2]) & (lon >= b[1])
                              & (lon <= b[3]) & (best > rk))[0]
            if cand.size == 0:
                continue
            hit = self._inside(ring, lat[cand], lon[cand])
            for h in holes:
                if hit.any():
                    hit &= ~self._inside(h, lat[cand], lon[cand])
            for i in cand[hit]:
                best[i] = rk
                out[int(i)] = role
        return out

    def role(self, lat: float, lon: float) -> "str | None":
        return self.roles_many([lat], [lon])[0]


def graded_roles_from_doc(d: _t.Mapping[str, _t.Any], rank=None) -> GradedRoles:
    """:class:`GradedRoles` from a parsed ``<ICAO>.graded.json`` document.

    The SAME document ``pads_rims_from_graded_doc`` reads: the caller
    parses once and builds both.  A ring shorter than 3 kept vertices is
    not a ring and is dropped, exactly as there."""
    by_id = {v[0]: (v[1], v[2]) for v in d["vertices"]}
    faces = []
    for f in d.get("faces", ()):
        ring = tuple(by_id[i] for i in f["ring"] if i in by_id)
        if len(ring) < 3:
            continue
        holes = tuple(h for h in (tuple(by_id[i] for i in hh if i in by_id)
                                  for hh in f.get("holes", ()) or ())
                      if len(h) >= 3)
        faces.append((str(f["role"]), str(f.get("ref", "")), ring, holes))
    return GradedRoles(faces, rank)


# ── §9 STILL RULES THE FILE (moved from ``placement_carrier`` for the
# 1,000-line law; re-exported there, so every caller and twin reads it
# as that module's) ─────────────────────────────────────────────────────

def senior_of(raw: _t.Sequence[_t.Any], grp: _t.Sequence[int]) -> int:
    """The body whose ANCHOR a group takes (11e (1)): the one with the
    most ground-contact feet among the group's GROUND bodies (§13 (3):
    an elevated member's vertices are not feet), ties to the earliest —
    except that a BASIN body's anchor always wins its group (§14 (2):
    floor, walls and parapet share the rim's one zero)."""
    return _senior_from(_senior_tiers(raw, grp))


def _senior_tiers(raw: _t.Sequence[_t.Any], idxs: _t.Iterable[int],
                  tiers: tuple = (None, None, None, None)) -> tuple:
    """:func:`senior_of`'s four running bests -- ground basin, ground, any
    basin, any -- as ``((feet, -index), index)``, folded over ``idxs`` onto
    ``tiers``: a group that GROWS is read for its new bodies only."""
    t = list(tiers)
    for i in idxs:
        k = (len(raw[i][3]), -i)
        ground, basin = not raw[i][4], raw[i][1] == _ar.BASIN
        for slot, ok in ((0, ground and basin), (1, ground), (2, basin), (3, True)):
            if ok and (t[slot] is None or k > t[slot][0]):
                t[slot] = (k, i)
    return tuple(t)


def _senior_from(t: tuple) -> int:
    if t[1] is not None:
        return (t[0] or t[1])[1]
    return (t[2] or t[3])[1]


_own_senior = senior_of


def group_at_zero(groups: _t.Sequence[_t.Sequence[int]],
                  raw: _t.Sequence[_t.Any], zero: float | None, tol_m: float,
                  senior_of: _t.Callable[[_t.Any, _t.Sequence[int]], int],
                  ground: float | None = None,
                  memo: dict | None = None,
                  near: _t.Sequence[tuple[float, float, float, float]] = (),
                  boxes: _t.Sequence[tuple[float, float, float, float] | None] = (),
                  reach_m: float = 0.0,
                  allowed: "_t.Collection[int] | None" = None) -> int:
    """The index of the member's own group standing at ``zero`` (within
    ``tol_m``), or ``-1``.

    §15 (1) says which terrain reading an elevated body takes; §9 still
    says which FILE it is written in, and two zeros that agree within the
    coarsening tolerance are one file by that rule.  So a roof whose
    carrier is another resource, but whose carrier's zero is the zero one
    of its own placement's groups already stands at, rides its own file:
    the same height, one file fewer, and no reading changed.

    #2110: §16b (1) HOLDS HERE TOO — agreement is necessary and not
    sufficient; the group must be CONTIGUOUS IN PLAN with the body,
    within ``reach_m`` (``[placement] coarsen_reach_m``) of one of its
    bodies' ``boxes`` (one hull per raw body) from one of ``near`` (the
    joining body's).  Two zeros that agree NOW are moved apart by the
    unit seat and the group zero later: LOWS 1.0.539's Terminal_LOWS_77
    put 245 terminal pieces in the file of a 2-part foot 290 m east,
    which then sank them 1.38 m under the walls they rest on.  No
    ``near`` / ``boxes`` or ``reach_m <= 0`` is the pre-#2110 reading.
    ``allowed``: only these group indices (the caller's: the groups that
    move with the carrier)."""
    if zero is None or tol_m <= 0.0:
        return -1
    best, best_d = -1, tol_m
    # only the allowed groups are read, in the member's own order (the
    # tie-break below keeps the LAST nearest, so the order is the law's)
    order = (range(len(groups)) if allowed is None
             else sorted(gi for gi in allowed if 0 <= gi < len(groups)))
    for gi in order:
        g = groups[gi]
        # THE GROUP'S OWN READING, MEMOISED on its length: this is asked
        # once per carried piece over every group of the member, and
        # §16d (1) multiplies both (LEMD 29.6 M inner steps, 9 s of the
        # plan stage).  A group only ever GROWS, so its length is a
        # sufficient key, and the two readings below are the only ones
        # the loop takes.
        # A group that grew since is read for its NEW bodies only (the
        # running senior tiers and ground range), when the senior is this
        # module's own rule -- the length key alone made a growing group
        # quadratic (MMUN: 66 M reads over 8,191 asks)
        key = (gi, len(g))
        hit = None if memo is None else memo.get(key)
        if hit is None:
            run = (memo.get(("run", gi)) if memo is not None
                   and senior_of is _own_senior else None)
            n0, tiers, lo, hi = run if run is not None and run[0] <= len(g) else (
                0, (None,) * 4, None, None)
            new = g[n0:]
            gs = [float(raw[i][7]) for i in new
                  if len(raw[i]) > 7 and raw[i][7] is not None]
            if gs:
                lo = min(gs) if lo is None else min(lo, min(gs))
                hi = max(gs) if hi is None else max(hi, max(gs))
            if senior_of is _own_senior:
                tiers = _senior_tiers(raw, new, tiers)
                a = raw[_senior_from(tiers)][2]
            else:
                a = raw[senior_of(raw, g)][2]
            zs = (None if a.surface_z is None
                  else float(a.surface_z) - float(a.y_zero))
            hit = (zs, lo, hi)
            if memo is not None:
                memo[key] = hit
                if senior_of is _own_senior:
                    memo[("run", gi)] = (len(g), tiers, lo, hi)
        zs, gmin, gmax = hit
        if zs is None:
            continue
        # §16b (1): and only WITHIN one terrain group — a piece cut off
        # because the ground under it differs never rejoins a group
        # standing on the other ground
        if ground is not None and gmin is not None and (
                abs(gmin - float(ground)) > tol_m
                or abs(gmax - float(ground)) > tol_m):
            continue
        d = abs(zs - zero)
        # #2110's contiguity is a pure filter of the group, asked LAST (#412:
        # 4.8 M plan gaps, 7.6 s of the HECA plan stage, nearly all of them
        # for groups whose zero then failed): a group it refuses is skipped
        # exactly as before, and only one that would win is asked
        if d <= best_d and not (reach_m > 0.0 and near and boxes and not any(
                any_gap_within(a, [boxes[i] for i in g
                                   if i < len(boxes) and boxes[i]], reach_m)
                for a in near)):
            best, best_d = gi, d
    return best
