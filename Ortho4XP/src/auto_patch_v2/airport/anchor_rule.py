"""THE GENERIC ANCHOR RULE (owner RULINGS 2026-09-11e (2); spec
``object-placement-spec.md`` §9, superseding §6's per-class table).

X-Plane places an ``OBJECT`` (AGL) placement's ORIGIN at the design
surface under its anchor.  So the anchor is not a label and not a class:
it is THE FOOTPRINT POINT WHERE THE DESIGN SURFACE EQUALS THE BODY'S
INTENDED ZERO.  In one reading —

    the body's ZERO PLANE, in world height:
        D = median over its ground-contact vertices of (surface(v) - y_v)
    the ANCHOR: the ground-contact vertex v minimising |surface(v) - y_v - D|,
        ties to the vertex whose authored y is nearest the object's zero
    the body's y_zero: that vertex's own authored y

— because anchoring at ``v`` puts the body's authored ``y = y_v`` on the
ground there, i.e. its ``y = 0`` plane at ``surface(v) - y_v``, and every
other foot then renders ``zero(f) - zero(v)`` off its own ground.  So the
vertex whose GROUND IS AT THE OBJECT'S ZERO is the vertex whose reading of
the zero plane IS the body's, and the residual left over is the body's
AUTHORED RELIEF — exactly what 11e (2)'s "authored relief beyond its
skirt" names.  (Scoring ``|surface(v) - D|`` instead — the sentence read
without the vertex's own y — measures a body's SKIRT DEPTH, not its
relief: at LEMD it reported 1,012 of 1,403 bodies as having no point at
their zero because their feet are authored 0.6 m below it.)  It falls out
of nothing but the surface and the authored geometry:

* a PIT object (rim authored at ``y = 0``, floor plate 7 m down over a
  basin cut 7 m down) reads ``D = grade`` from both its rings and anchors
  on its RIM (``|grade - D| = 0``; the floor ring scores 7);
* a TUNNEL object whose zero is its ROAD LEVEL (the floor ring at
  ``y = 0`` over the cut floor, its wall crests 5 m up at grade) reads
  ``D = floor`` and anchors on its FLOOR RING;
* a building on a pad, a skirted building, a fence segment: every foot
  reads the same zero plane, and the tie goes to the foot whose authored
  ``y`` is nearest the object's own zero.

A body with NO such point within ``[placement] split_tol_m`` — authored
relief larger than its skirt, so no single terrain sample describes it —
anchors at its LOW-SIDE FOOT (the ground-contact foot whose design
surface is lowest) and is REPORTED with the residual (11e (2)).  A body
whose surface reads NOWHERE (outside every graded face, where the DEM
governs) is likewise reported, never guessed at.

THE CLASS IS NOW A LABEL.  :func:`classify_body` still names what a body
IS — the report and the census read by class, and 11a's elevated DECK
still takes no anchor of its own (it is merged into the building it
abuts) — but no class picks a different POINT any more: the per-class
table of §6 was the round-1 reading and is superseded.

WHAT IS AND IS NOT A NUMBER HERE
--------------------------------

No law constant lives in this module.  The design surface is read through
one injected callable ``surface(lat, lon) -> z | None``, and the
tolerance ``tol_m`` is passed in by the caller from
``[placement] split_tol_m``.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import typing as _t

import numpy as np

from ..model.placement import TOL_DEG as _TOL_DEG
from .cut_portal_seat import CUT_BRIDGE_PLATE, PORTAL_PLATE
from .hung_wall_seat import WALL_TOP_PLATE

__all__ = ["BodyClass", "Anchor", "Datum", "PadRing", "RimRing", "classify_body",
           "anchor_for", "roof_on_posts", "datum_of", "keep_off_row", "rim_of", "ring_of_part", "rim_anchor_point",
           "rim_point",
           "pad_majority", "fold_pad_ref", "pad_contains",
           "water_level_under", "hangs_over_water", "box_points",
           "BUILDING", "SKIRTED", "BASIN", "LINE_SEGMENT", "DECK", "PLATE_ONLY", "OTHER"]

BUILDING = "building"
SKIRTED = "skirted"
BASIN = "basin"
LINE_SEGMENT = "line_segment"
DECK = "deck"
PLATE_ONLY = "plate_only"
OTHER = "other"

BodyClass = str
#: ``surface(lat, lon) -> z | None`` — the design surface, or ``None``
#: where none was graded.
Surface = _t.Callable[[float, float], "float | None"]


@_dc.dataclass(frozen=True)
class PadRing:
    """One emitted object pad: its ``(lat, lon)`` ring and the face ref
    that named it (``building16``)."""

    ref: str
    ring: tuple[tuple[float, float], ...]
    #: §16f (4): the ring's own vertex HEIGHTS, in ring order — THE PAD'S
    #: OWN PLANE, which is what a family's pad group is seated on
    #: (RULINGS 2026-09-13aq (i)).  Empty where the caller read the ring
    #: without them (every twin that builds a pad by hand).
    z: tuple[float, ...] = ()
    #: EVERY FACE OF THIS REF, folded (owner RULINGS 2026-09-17t/u, fix
    #: C).  A `building` ref is one PAD and may be emitted as several
    #: FACES: LEMD's ``building45`` is five, 25,928 m² (min 614.77) to
    #: 72,620 m² (min 615.18), and :func:`pad_plurality` / :func:`pad_
    #: majority` counted the ref's contacts but kept the LAST FACE they
    #: matched — an ITERATION-ORDER datum with a 0.41 m swing.  A folded
    #: PadRing carries every face's ring here and every face's heights in
    #: ``z``, so the min/median a caller takes is the REF's and its
    #: containment test (:func:`pad_contains`) is the ref's too.  Empty
    #: for a single-face or hand-built ring, where ``ring`` is the whole
    #: pad.
    rings: tuple[tuple[tuple[float, float], ...], ...] = ()
    #: #2385: ``((partition unit id, air_y), ...)`` -- the airside floor the
    #: patch held a split-level terminal on this block at
    #: (``airport/terminal_floor``); empty for every other pad
    floors: tuple[tuple[str, float], ...] = ()


@_dc.dataclass(frozen=True)
class RimRing:
    """One emitted ``basin_wall`` / ``structure_rim`` ring."""

    ref: str
    ring: tuple[tuple[float, float], ...]
    #: §14a: the ring's own vertex HEIGHTS, in ring order.  §24 (1) puts
    #: the rim vertices at the APRON's level, so this is not a constant:
    #: LEMD's T4 pit runs 597.68 … 599.52 over its 59 nodes, and the arcs
    #: of ``basin_ring.arcs_of`` are cut on it.  Empty where the caller
    #: read the ring without its heights (every twin that builds a ring
    #: by hand, and the pre-§14a readers) — the arc cut is then not armed
    #: and §14 (2)'s single rim point stands.
    z: tuple[float, ...] = ()


@_dc.dataclass(frozen=True)
class DeckFace:
    """§49 (1): one emitted ``bridge_deck:*`` face — its ``(lat, lon)``
    ring and the ring's own vertex HEIGHTS in ring order, exactly
    parallel to :class:`PadRing`.  The region is NOT a pad and NOT a rim:
    a body on it is never ``building`` and never BASIN."""

    ref: str
    ring: tuple[tuple[float, float], ...]
    z: tuple[float, ...] = ()


def _deck_bbox(d: DeckFace) -> tuple[float, float, float, float]:
    las = [p[0] for p in d.ring]
    los = [p[1] for p in d.ring]
    return (min(las), min(los), max(las), max(los))


def _ring_edge_dist_m(ring: _t.Sequence[tuple[float, float]],
                      lat: float, lon: float) -> float:
    """plan distance from the point to the nearest ring EDGE, metres"""
    ml, mo = _m_per_deg(lat)
    best = math.inf
    n = len(ring)
    for i in range(n):
        a, b = ring[i], ring[(i + 1) % n]
        ax, ay = (a[1] - lon) * mo, (a[0] - lat) * ml
        bx, by = (b[1] - lon) * mo, (b[0] - lat) * ml
        dx, dy = bx - ax, by - ay
        ll = dx * dx + dy * dy
        t = 0.0 if ll == 0.0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / ll))
        best = min(best, math.hypot(ax + t * dx, ay + t * dy))
    return best


def deck_of(decks: _t.Sequence[DeckFace], lat: float, lon: float,
            edge_m: float = 0.0) -> DeckFace | None:
    """The deck face whose ring holds the point — or whose ring EDGE is
    within ``edge_m`` of it (``[deck] edge_m``: a PARAPET stands on the
    deck's edge, OUTSIDE the emitted road face, so LEMD's Bridge2 walls
    read 17–44 % of their plan boxes inside the bare ring and 54–94 %
    within 6 m of it; the pier b1 reads 7 %) — or ``None``."""
    for d in decks:
        if len(d.ring) < 3:
            continue
        b = _deck_bbox(d)
        e = edge_m / 100_000.0                      # a generous degree pad
        if not (b[0] - e <= lat <= b[2] + e and b[1] - e <= lon <= b[3] + e):
            continue
        if _inside(d.ring, lat, lon):
            return d
        if edge_m > 0.0 and _ring_edge_dist_m(d.ring, lat, lon) <= edge_m:
            return d
    return None


def deck_z_at(deck: DeckFace, lat: float, lon: float) -> float | None:
    """§49 (3): THE DECK'S OWN SURFACE at a point — a least-squares plane
    over the ring's vertices (the emitted surface, never the median of
    foot boxes), clamped to the ring's own height range; the nearest
    vertex where the ring carries fewer than three heights or is
    degenerate.  ``None`` for a ring without heights."""
    n = min(len(deck.ring), len(deck.z))
    if n == 0:
        return None
    ml, mo = _m_per_deg(lat)
    la0 = sum(p[0] for p in deck.ring[:n]) / n
    lo0 = sum(p[1] for p in deck.ring[:n]) / n
    pts = [((p[0] - la0) * ml, (p[1] - lo0) * mo, float(z))
           for p, z in zip(deck.ring[:n], deck.z[:n])]
    zmin, zmax = min(q[2] for q in pts), max(q[2] for q in pts)
    x, y = (lat - la0) * ml, (lon - lo0) * mo
    if n >= 3:
        # normal equations for z = a + b·x + c·y
        sx = sum(q[0] for q in pts); sy = sum(q[1] for q in pts)
        sz = sum(q[2] for q in pts)
        sxx = sum(q[0] * q[0] for q in pts); syy = sum(q[1] * q[1] for q in pts)
        sxy = sum(q[0] * q[1] for q in pts)
        sxz = sum(q[0] * q[2] for q in pts); syz = sum(q[1] * q[2] for q in pts)
        m = [[float(n), sx, sy, sz], [sx, sxx, sxy, sxz], [sy, sxy, syy, syz]]
        ok = True
        for i in range(3):
            piv = max(range(i, 3), key=lambda r: abs(m[r][i]))
            if abs(m[piv][i]) < 1e-9:
                ok = False
                break
            m[i], m[piv] = m[piv], m[i]
            for r in range(3):
                if r != i:
                    f = m[r][i] / m[i][i]
                    m[r] = [a - f * b for a, b in zip(m[r], m[i])]
        if ok:
            a, b, c = (m[i][3] / m[i][i] for i in range(3))
            return min(zmax, max(zmin, a + b * x + c * y))
    q = min(pts, key=lambda q: (q[0] - x) ** 2 + (q[1] - y) ** 2)
    return q[2]


def deck_datum_of(points: _t.Sequence[tuple[float, float]],
                  decks: _t.Sequence[DeckFace], on_fraction: float = 0.5,
                  edge_m: float = 0.0
                  ) -> "tuple[DeckFace, tuple[tuple[int, float], ...]] | None":
    """§49 (2)/(3): the ONE deck at least ``on_fraction`` of ``points``
    stand on, with the deck's own surface at each on-deck point as
    ``(index, z)`` — or ``None`` (no deck, no majority, no heights)."""
    if not decks or not points:
        return None
    hits: dict[str, list[int]] = {}
    by_ref: dict[str, DeckFace] = {}
    for i, (la, lo) in enumerate(points):
        d = deck_of(decks, la, lo, edge_m)
        if d is not None:
            hits.setdefault(d.ref, []).append(i)
            by_ref[d.ref] = d
    if not hits:
        return None
    ref = max(hits, key=lambda r: (len(hits[r]), r))
    if len(hits[ref]) < on_fraction * len(points):
        return None
    d = by_ref[ref]
    on = []
    for i in hits[ref]:
        z = deck_z_at(d, points[i][0], points[i][1])
        if z is not None:
            on.append((i, float(z)))
    return (d, tuple(on)) if on else None


@_dc.dataclass(frozen=True)
class Anchor:
    """Where the body's placement goes and what its zero is."""

    body_class: BodyClass
    lat: float
    lon: float
    y_zero: float
    reason: str
    #: the design surface under the anchor, ``None`` outside every face
    surface_z: float | None = None
    #: the authored-frame offset the split writer subtracts (§4.3)
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
    #: §16e: this anchor came from a DATUM (a crest plate, a deck top) —
    #: an authored height the law puts AT the ground at named stations,
    #: not a foot the body stands on.  The keep test reads it: a
    #: one-body placement whose datum moved it off its authored row must
    #: be WRITTEN, and a kept row would put its zero back on the datum
    #: point it was moved off.
    datum: bool = False
    #: §16f (1): the FAMILY whose one zero plane this anchor is on, or
    #: ``""``.  Published per body as ``family_of`` — a carried body
    #: takes its carrier's anchor and so is published with its carrier's
    #: family, which is what "the family stays together" means.
    family: str = ""
    #: §16g (6) (owner RULINGS 2026-09-13cn): this body CONNECTS two
    #: footprint units — ``"<unit a>|<unit b>"``, an empty side meaning
    #: open ground.  It is seated on its HIGH end's unit datum until §10's
    #: station cut is written for it, and it never falls to §16c's
    #: low-side foot; the pair is published so the census can name the two
    #: units the piece has to reach.
    connector_of: str = ""
    #: §16g (2): THIS ANCHOR IS A FOOTPRINT-UNIT SEAT — one rigid zero for
    #: the whole unit, chosen by the unit's datum rule and DELIBERATELY
    #: not the ground under this body's own feet.  Read by
    #: ``placement_carrier``'s §16a (2) ground test, which exists to
    #: refuse a MIS-anchored carrier ("it would carry its own error") and
    #: must not read a lawful unit seat as one: §16g (2) is "no per-member
    #: cut, no carrier search, NO GROUND TEST BETWEEN MEMBERS".  Set only
    #: by ``footprint_unit._seat``.
    unit_seat: bool = False
    #: owner RULINGS 2026-10-19aq (#721): the footprint unit this body LEFT
    #: — its own ground lies far below that unit's datum, so it stands on
    #: its own ground.  A piece it carries rides IT, never the unit it left
    #: (``footprint_carry.contents_seat``).  Set only by ``footprint_unit``.
    left_unit: str = ""
    #: §9a (#2063 round 3, RULINGS 2026-11-13y (5)): this anchor is an
    #: ISOLATED share's — its lowest contact feet, one frame for every body
    #: of the share (``isolated_seat``); ``""`` for every other anchor.  No
    #: group seat, bind or carrier search moves it.  Set only by
    #: ``isolated_seat``.
    isolated: str = ""


# ── geometry helpers (plan, in degrees scaled to metres) ─────────────────

#: metres per degree, MEMOISED at 1e-4 deg of latitude (11 m): the value
#: changes by ~1e-5 m/deg over that, and §16b's cut asks for it three
#: million times per airport (2.6 s of the LEMD plan stage, measured).
_MPD: dict[int, tuple[float, float]] = {}
#: the memo's latitude quantum: one key per 1e-4 deg (~11 m of latitude)
_MPD_KEYS_PER_DEG = 10_000.0


def _m_per_deg(lat: float) -> tuple[float, float]:
    """Metres per degree of latitude and longitude at ``lat``, memoised
    per 1e-4 deg of latitude.

    THE MEMO IS EXACT AND ORDER-INDEPENDENT (RULINGS 2026-09-13df chip):
    the value stored under a key is computed AT THE KEY'S OWN LATITUDE
    (``k / 1e4``), never at the latitude of whichever caller touched the
    key first.  It used to key on ``int(lat * 1e4)`` and store the
    caller's value, so ``placement_family.union_area_m2`` sampling a slab
    midpoint at 40.00009 N left key 400000 holding 85393.88093 m/deg of
    longitude where a cold call at 40.0 gives 85393.93697 — and a fixture
    whose ring node sat at exactly 50 m of longitude read
    49.99999999998842 after that caller and 50.00000000000935 before it.
    A memo whose answer depends on call order is a hidden global; this one
    answers ``f(round(lat, 4))`` whoever asks, whenever.  The key rounds to
    the NEAREST quantum (half the error of truncation).
    """
    k = round(lat * _MPD_KEYS_PER_DEG)
    hit = _MPD.get(k)
    if hit is None:
        r = math.radians(k / _MPD_KEYS_PER_DEG)
        hit = (111_132.954 - 559.822 * math.cos(2 * r)
               + 1.175 * math.cos(4 * r),
               111_412.84 * math.cos(r) - 93.5 * math.cos(3 * r))
        if len(_MPD) > 100_000:
            _MPD.clear()
        _MPD[k] = hit
    return hit


def _inside(ring: _t.Sequence[tuple[float, float]], lat: float, lon: float) -> bool:
    """Ray casting over a ``(lat, lon)`` ring."""
    n = len(ring)
    inside = False
    j = n - 1
    for i in range(n):
        ai, aj = ring[i], ring[j]
        if (ai[0] > lat) != (aj[0] > lat):
            x = ai[1] + (lat - ai[0]) * (aj[1] - ai[1]) / (aj[0] - ai[0])
            if lon < x:
                inside = not inside
        j = i
    return inside


#: :func:`_pad_of`'s screen margin in degrees of longitude: a crossing's
#: interpolated longitude can round past the ring's own extreme by an ulp
#: (~1e-14 deg), so the box is widened far beyond that and the screen
#: never drops a point the ray cast would have counted in.
_PAD_OF_LON_SLACK = 1e-9


def _pad_of(pads: _t.Sequence[PadRing], lat: float, lon: float) -> PadRing | None:
    """The first pad (in ``pads`` order) whose ring holds the point.  The
    ray cast is pre-screened by the ring's box (hoisted per pads object,
    :func:`_pad_boxes`): a latitude outside the ring's span crosses no
    edge, and a longitude beyond its span (past the slack) crosses an
    even count of edges on one side — the same answer, without the cast
    (#412: 2.8 M casts, 6.4 s of the HECA plan stage)."""
    for p, y0, x0, y1, x1 in _pad_boxes(pads, _PAD_OF_BOXES):
        if (y0 <= lat <= y1 and x0 - _PAD_OF_LON_SLACK <= lon
                <= x1 + _PAD_OF_LON_SLACK and _inside(p.ring, lat, lon)):
            return p
    return None


#: §16d (6): what share of a body's ground contacts must stand on ONE
#: emitted pad before the pad is the body's ground.  A MAJORITY reading,
#: not a law constant: the sentence is "lies mostly on a `building` pad".
PAD_MAJORITY = 0.5

#: The pads' bounding boxes, HOISTED (lane ``v2cost2``, RULINGS
#: 2026-09-14q item 5).  :func:`pad_majority` is asked once per ground
#: contact per body — OTHH 191,661 times — and rebuilt every pad's box
#: from its ring on each call (656 M ``max()``).  The pads are ONE tuple
#: per plan, so the boxes are cached against that object's identity (the
#: tuple is held here, so its ``id`` cannot be reused while cached) and
#: the cache is a single slot: a second plan in one process replaces it.
_PAD_BOXES: dict[str, _t.Any] = {"pads": None, "boxes": ()}
#: :func:`_pad_of`'s own slot of the same hoist (its pads object is not
#: :func:`pad_majority`'s, and one slot shared by two would thrash)
_PAD_OF_BOXES: dict[str, _t.Any] = {"pads": None, "boxes": ()}


def _pad_boxes(pads: _t.Sequence[PadRing], slot: "dict[str, _t.Any] | None" = None):
    """``[(pad, lat_min, lon_min, lat_max, lon_max), ...]`` for ``pads``,
    computed once per pads object (module note), in ``slot``
    (:data:`_PAD_BOXES` unless given)."""
    slot = _PAD_BOXES if slot is None else slot
    if slot["pads"] is pads:
        return slot["boxes"]
    boxes = [(p, min(v[0] for v in p.ring), min(v[1] for v in p.ring),
              max(v[0] for v in p.ring), max(v[1] for v in p.ring))
             for p in pads if len(p.ring) >= 3]
    slot["pads"] = pads
    slot["boxes"] = boxes
    slot.pop("arrays", None)
    return boxes


def _box_arrays(pads: _t.Sequence[PadRing], slot: "dict[str, _t.Any] | None"):
    """:func:`_pad_boxes` of ``pads`` as four float arrays (``lat_min,
    lon_min, lat_max, lon_max``), held in the same slot."""
    boxes = _pad_boxes(pads, slot)
    slot = _PAD_BOXES if slot is None else slot
    got = slot.get("arrays")
    if got is None:
        cols = np.array([b[1:] for b in boxes], dtype=float).reshape(-1, 4)
        got = slot["arrays"] = tuple(np.ascontiguousarray(cols[:, i]) for i in range(4))
    return boxes, got


def first_pads_holding(pads: _t.Sequence[PadRing], cands: _t.Sequence[_t.Sequence[float]],
                       slot: "dict[str, _t.Any] | None" = None) -> list:
    """Per point of ``cands`` (``(lat, lon, ...)``), the FIRST pad in
    ``pads`` order whose closed box holds it and whose ring holds it
    (:func:`_inside`), else ``None`` -- the scan :func:`pad_majority` and
    ``placement_family.pad_plurality`` ran per point over every box, the
    same answer bit for bit (#2206): the boxes (hoisted in ``slot``,
    :func:`_pad_boxes`) are screened for a block of points at once with
    the same float comparisons, and only the screened pads are ray cast,
    in pads order."""
    boxes, (y0, x0, y1, x1) = _box_arrays(pads, slot)
    out: list = [None] * len(cands)
    if not boxes or not cands:
        return out
    la = np.array([c[0] for c in cands], dtype=float)
    lo = np.array([c[1] for c in cands], dtype=float)
    rows = max(1, 4_000_000 // len(boxes))
    for r0 in range(0, len(cands), rows):
        a, o = la[r0:r0 + rows, None], lo[r0:r0 + rows, None]
        ii, jj = np.nonzero((y0 <= a) & (a <= y1) & (x0 <= o) & (o <= x1))
        done = -1
        for i, j in zip(ii.tolist(), jj.tolist(), strict=True):
            if i == done:
                continue
            c, p = cands[r0 + i], boxes[j][0]
            if _inside(p.ring, c[0], c[1]):
                out[r0 + i], done = p, i
    return out


def fold_pad_ref(pads: _t.Sequence[PadRing], ref: str) -> "PadRing | None":
    """EVERY FACE OF ``ref``, AS ONE PAD (owner RULINGS 2026-09-17t/u, fix
    C — a pure defect).

    ``pad_plurality`` / :func:`pad_majority` already COUNT a body's ground
    contacts per REF; what they returned was whichever FACE of that ref
    the scan touched last, so the datum a caller read off ``p.z`` was
    decided by iteration order.  Measured at LEMD: ``building45`` is five
    faces and the T4 unit's 64 bodies took ``min(p.z)`` over ONE of them
    — 614.77 against the containing face's 615.18, a 0.41 m swing, and
    that vertex 590 m from the owner's points.

    The fold keeps the LARGEST face as ``ring`` (so a reader that predates
    ``rings`` still gets a real polygon of the pad) and publishes every
    face in ``rings`` and every face's heights, in face order, in ``z``.
    ``None`` where the ref names no ring with three vertices."""
    faces = [p for p in pads if p.ref == ref and len(p.ring) >= 3]
    if not faces:
        return None
    if len(faces) == 1:
        return faces[0]
    big = max(faces, key=lambda p: (len(p.ring), p.ring))
    return PadRing(ref, big.ring,
                   tuple(v for p in faces for v in p.z),
                   tuple(p.ring for p in faces),
                   tuple(sorted({f for p in faces for f in p.floors})))


def pad_contains(pad: "PadRing | None", lat: float, lon: float) -> bool:
    """Is this point inside the PAD — any FACE of it (fix C)?  The one
    containment test every caller of :func:`fold_pad_ref`'s result takes;
    reading ``_inside(pad.ring, …)`` directly would ask only the largest
    face and drop the contacts standing on the ref's other faces."""
    if pad is None:
        return False
    for r in (pad.rings or (pad.ring,)):
        if len(r) >= 3 and _inside(r, lat, lon):
            return True
    return False


def pad_majority(cands: _t.Sequence[tuple[float, float, float, float]],
                 pads: _t.Sequence[PadRing]) -> "PadRing | None":
    """§16d (6): THE PAD A BODY STANDS ON (owner RULINGS 2026-09-13m).

    A building's own pad is graded to ITS level (§20) and the apron
    beside it is not; a body whose footprint spills off the pad has
    ground contacts on both, and the generic rule then anchors it
    wherever the zero-plane test happens to land — at KCLT's terminal
    ONE pad (`building80`, 1.19 m of relief over 900 m) carries 213
    bodies whose zeros spread 210.5-223.7 m, and the 133 whose anchor
    point landed on apron or adjacent ground are the whole of that
    spread: the 80 whose anchor landed ON the pad agree with it to
    1.13 m.

    So: where more than :data:`PAD_MAJORITY` of a body's ground contacts
    stand inside ONE pad, that pad is the body's ground and the anchor is
    chosen among the contacts ON it.  ``None`` where no pad holds a
    majority — the generic rule then reads as before.

    The ring test is pre-screened by the ring's own bounding box: a
    terminal publishes hundreds of pads and this is asked once per ground
    contact per body."""
    if not pads or not cands:
        return None
    hits: dict[str, tuple[PadRing, int]] = {}
    for p in first_pads_holding(pads, cands):
        if p is not None:
            got = hits.get(p.ref)
            hits[p.ref] = (p, (got[1] if got else 0) + 1)
    if not hits:
        return None
    p, n = max(hits.values(), key=lambda q: q[1])
    # fix C: the winner is a REF, so hand back EVERY face of it
    return (fold_pad_ref(pads, p.ref) or p) \
        if n > PAD_MAJORITY * len(cands) else None


def rim_of(rims: _t.Sequence[RimRing], lat: float, lon: float) -> RimRing | None:
    """The emitted ``structure_rim`` ring this point stands INSIDE, if
    any — the body's OWN ring (§14 (2))."""
    for r in rims:
        if len(r.ring) >= 3 and _inside(r.ring, lat, lon):
            return r
    return None


def ring_of_part(rims: _t.Sequence[RimRing], lat: float, lon: float,
                 feet: _t.Sequence[tuple[float, float, float]] = ()) -> RimRing | None:
    """§14 (2) AMENDED (issue #526; spec §14 (2) (a)): THE RING A COMPONENT
    STANDS IN — by its plan centroid, else by its FEET.

    The centroid was the only witness, and a CONCAVE shell's centroid
    leaves its own ring: the 283 x 179 m L-shaped trench shell at the
    owner's OTHH site had its centroid 19 m outside ``basin_wall:0`` with
    all four feet inside it, read ``skirted`` and was seated on the
    trench floor 2.68 m under grade.  A component whose centroid stands
    in NO ring is therefore read where it stands — the ring more than
    half of ALL its feet stand inside (the plurality ring among them).

    THE ORDER IS MEASURED, NOT A PREFERENCE: feet-first was tried and
    REFUTED on the closing build (lane basins526).  With §47 (3) amended
    the rim ring hugs the object's outline, and a sump whose plate
    reaches that outline has its feet ON the ring — ray casting reads
    half of them outside — so four basin bodies of one drain fell to
    ``plate_only`` on the trench floor while their centroids stood
    squarely inside their rings.  The centroid is exact for every convex
    shell; the feet decide only where it says nothing.  ONE
    implementation for the class (``placement_body``), the floor-member
    read and the rim anchor (``_basin_rim_anchor``)."""
    r = rim_of(rims, lat, lon)
    if r is not None or not feet:
        return r
    hits: dict[str, list] = {}
    n_in = 0
    for f in feet:
        q = rim_of(rims, f[0], f[1])
        if q is None:
            continue
        n_in += 1
        hits.setdefault(q.ref, [q, 0])[1] += 1
    if 2 * n_in <= len(feet):
        return None
    return max(hits.values(), key=lambda t: t[1])[0]


# ── §16e: THE DATUM (owner RULINGS 2026-09-13k; Fable 2026-09-13n) ───────

@_dc.dataclass(frozen=True)
class Datum:
    """AN AUTHORED HEIGHT THE LAW PUTS AT THE GROUND, AND WHERE IT READS IT.

    §16e's two datums are one rule with two readings, and both were
    already computed and stamped into the plan by the patch half while
    NOTHING in the placement path read them:

    * the CREST PLATE (§16e (1), ``plate_y`` / ``plate_stations``): a
      tunnel wall's top plate is flush with the ground at its wall band
      (``[tunnel.object] plate_datum = "ground"``, RULINGS 2026-09-05n-4).
    * the DECK TOP (§16e (2), ``deck_top_y`` / ``deck_end_stations``): a
      single-layer span over water meets the land at its END LINES
      (R12's abutment reading), and its feet land where they may.

    ``y`` is the AUTHORED y that must meet the ground — for a plate,
    ``plate_y`` less ``plate_clearance_m`` (§24 (2): a basin plate's
    stations lie on the trench floor, which stands that far under it) —
    and ``stations`` the points whose ground it must meet."""

    y: float
    stations: tuple[tuple[float, float], ...]
    label: str
    #: §16e (6): the deck's two END LINES ``((a, b), (c, d))`` in
    #: ``(lat, lon)`` — what the LANDWARD WALK walks, one line at a time,
    #: away from the span.  Empty for a crest plate (a wall band does not
    #: walk) and for a deck whose plan carries no ends.
    ends: tuple[tuple[tuple[float, float], tuple[float, float]], ...] = ()
    #: §16e (6): the walk's step and its reach (``[bridge]
    #: abutment_sample_step_m`` / ``abutment_walk_max_m``) and the
    #: LEVEL tolerance that says an end line has left the bank
    #: (``[placement] split_tol_m`` — the same 0.3 m that says one
    #: terrain group).  All zero = the walk is not armed and the
    #: stations are read where they stand, which is §16e (2) exactly.
    step_m: float = 0.0
    walk_max_m: float = 0.0
    level_tol_m: float = 0.0
    #: the deck's plan ring ``(lat, lon)``: 22p reads the ground at the
    #: anchor as the road under the span only where the anchor stands
    #: inside it (``bridge_approach.approach_seat``); empty = not read.
    #: Set only by the class-B reading (``free_bridge_seat``); an all-deck
    #: frame's datum (22d / 22p) leaves it empty
    ring: tuple[tuple[float, float], ...] = ()
    #: #2065 A3 rule 9: per end of ``ends``, whether the terrain is graded up
    #: to it (a KEPT bridge's ``Member.deck_end_graded``): the seat leaves a
    #: graded end out (``bridge_approach.approach_seat``).  Empty = none.
    graded: tuple[bool, ...] = ()
    #: the deck top AT each of ``ends`` (#2086, ``deck_riders``: a bridge of
    #: a deck and the structure riding it, authored on a grade); empty =
    #: ``y`` at both (``bridge_approach.approach_seat``)
    tops: tuple[float, ...] = ()
    #: #2090: a KEPT bridge's PREDICTED seat (``Member.anchor_zero``, the
    #: zero the pack stage graded its ends to): the seat where every end is
    #: ``graded`` (``bridge_approach.approach_seat``); None = not kept.
    zero: "float | None" = None


def datum_of(m: _t.Any, *, abutment_step_m: float = 0.0,
             abutment_walk_max_m: float = 0.0,
             level_tol_m: float = 0.0,
             free_standing: bool = False) -> "Datum | None":
    """§16e: the datum ONE MEMBER carries, or ``None``.

    Read off the plan's own member record by attribute, so that a twin
    can hand in any object with the fields and no model import comes
    into this module.

    THE CREST RULE KEYS ON ``plate_y``, NEVER ON THE BASIN
    CLASSIFICATION (§16e (1)).  ``plate_y <= 0`` is a FLOOR-plate basin —
    LEMD's pits, OTHH's 8 drainage basins — whose zero is its RIM by
    §14 (2), and those are left exactly where they are: the datum here is
    the CREST plate, the ``plate_y > 0`` reading that §5's MSL->AGL
    conversion left standing +5 … +10 m over the rim at OTHH's nine
    tunnel walls.

    THE DECK RULE asks the two conditions §16e (2) names: the ring stands
    over NO graded face (``deck_datum_z`` is ``None`` — a flyover with
    land under its ring is untouched) and the member's components reach
    NO ground within the ring (no part of it carries a foot).  A deck
    with feet is a deck that meets the ground somewhere and the generic
    rule reads it there.

    §16e (5): A PARTLESS DECK MEMBER IS A BODY, and it reaches this rule
    with ``parts`` empty — the ``feet`` test below is then vacuously
    true, which is the answer the law wants (a member with no genuine
    solid has no foot anywhere).

    §16e (6): the walk's three numbers ride the Datum rather than this
    module, which holds no law constant.

    AS AMENDED BY owner RULINGS 2026-10-22d (#1214): "For all bridges,
    the priority is the road/taxiway deck sitting flush with terrain,
    even if that requires some of its pillar/supports to sink OR float."
    A FREE-STANDING deck (``free_standing``: every member of its shared
    frame is a deck — a bridge, not a terminal's viaduct, which 10-03e
    keeps riding its unit) takes the deck-top datum WITH its feet, and a
    signature deck that the plan stamped no stations for reads them off
    its own END LINES (``deck_ends``, ``rebake_plan.end_line_stations``
    — the one derivation).  KMCI's perimeter highway bridges seated on
    their low-side pier, their deck ends metres off the road."""
    plate_y = getattr(m, "plate_y", None)
    # owner RULINGS 2026-10-27u (#1201): A RUNWAY-END WALLED PLATE sits flush
    # with the safety area at its stations, at any authored height (KSEA
    # 16R's plate is authored at y -9.90), its feet going where that puts them
    if (plate_y is not None and getattr(m, "plate_kind", "") == "walled"
            and getattr(m, "plate_stations", ())):
        return Datum(float(plate_y), tuple(m.plate_stations),
                     "walled plate (RULINGS 2026-10-27u)")
    # A SPLIT-LEVEL BUILDING'S LOWER FLOOR meets its pit floor at its
    # stations at any authored height (owner 2026-11-05/06, #1909;
    # ``pipeline/rebake_inputs.SPLIT_PLATE``): a floor authored under the
    # zero is no rim-seated basin plate
    if (plate_y is not None and getattr(m, "plate_kind", "") == "split_level"
            and getattr(m, "plate_stations", ())):
        return Datum(float(plate_y), tuple(m.plate_stations),
                     "split-level lower floor (#1909)")
    # an EDGE BRIDGE's top is flush with the airside it edges (owner RULINGS
    # 2026-10-27r; ``pipeline/rebake_inputs._edge_seat_plates``): its zero at
    # its seat, ahead of the basin rim its trench draws.  A HUNG WEDGE
    # WALL's top is flush the same way, at any sign of its top y (#2099 P5b)
    if (plate_y is not None and getattr(m, "plate_kind", "") in ("edge", WALL_TOP_PLATE)
            and getattr(m, "plate_stations", ())):
        return Datum(float(plate_y), tuple(m.plate_stations),
                     "edge bridge (RULINGS 2026-10-27r)"
                     if m.plate_kind == "edge" else "wall-top plate (#2099 P5b)")
    # a RETAINING WALL's footing stands on the lowest ground beside it
    # (RULINGS 2026-11-20m, replacing 16d's upper ground; #1934 R3;
    # ``airport/retaining_seat``)
    if (plate_y is not None and getattr(m, "plate_kind", "") == "retaining"
            and getattr(m, "plate_stations", ())):
        return Datum(float(plate_y), tuple(m.plate_stations),
                     "retaining wall footing (RULINGS 2026-11-20m)")
    # a PORTAL IN A CUT stands its top on the cover beside the cut (#2120 R2
    # P2; ``airport/cut_portal_seat``): its foot goes where that puts it
    # ... and a BRIDGE OVER A PORTAL'S CUT its deck top at its cover-side
    # end (#2120 S; ``airport/cut_bridge``)
    if (plate_y is not None
            and getattr(m, "plate_kind", "") in (PORTAL_PLATE, CUT_BRIDGE_PLATE)
            and getattr(m, "plate_stations", ())):
        return Datum(float(plate_y), tuple(m.plate_stations),
                     "portal in a cut (#2120)" if m.plate_kind == PORTAL_PLATE
                     else "bridge over a portal's cut, deck top flush at its cover-side "
                          "end (#2120 S; RULINGS 2026-10-22m)")
    if plate_y is not None and float(plate_y) > 0.0:
        st = tuple(getattr(m, "plate_stations", ()) or ())
        if st:
            clear = float(getattr(m, "plate_clearance_m", 0.0) or 0.0)
            return Datum(float(plate_y) - clear, st, "crest plate")
    top = getattr(m, "deck_top_y", None)
    if (top is not None and getattr(m, "deck_datum_z", None) is None
            and getattr(m, "deck_kind", "") in ("flag", "signature")):
        st = tuple(getattr(m, "deck_end_stations", ()) or ())
        ends = tuple(tuple((float(q[0]), float(q[1])) for q in ln)
                     for ln in (getattr(m, "deck_ends", None) or ()))
        if free_standing and not st and len(ends) >= 2 and abutment_step_m > 0.0:
            from .rebake_plan import end_line_stations
            st = tuple(end_line_stations(ends, abutment_step_m))
        if st and (free_standing or not any(
                getattr(p, "feet", ()) for p in getattr(m, "parts", ()))):
            return Datum(float(top), st, "deck top",
                         ends=ends if len(ends) >= 2 else (),
                         step_m=float(abutment_step_m),
                         walk_max_m=float(abutment_walk_max_m),
                         level_tol_m=float(level_tol_m),
                         graded=tuple(bool(x) for x in
                                      (getattr(m, "deck_end_graded", ()) or ())),
                         zero=(None if not getattr(m, "deck_end_graded", ())
                               or getattr(m, "anchor_zero", None) is None
                               else float(m.anchor_zero)))
    return None


def keep_off_row(z_row: "float | None", anchor: "Anchor | None",
                 tol_m: float) -> bool:
    """§14 / §16e: MUST THIS ONE-BODY PLACEMENT BE WRITTEN rather than
    KEPT on its authored row?

    §14's reading: the keep is admitted only where the row and the anchor
    read the SAME design surface — on a shared-datum row the row IS the
    datum (LEMD: 73 of 104 one-body keeps draped more than 3 m from their
    own anchor's zero).

    §16e adds the case that reading cannot see: a body on a DATUM.  Two
    surfaces agreeing says nothing there — OTHH's `tunnel middle - east`
    reads the same ground at its wall band as at its row — because what
    the keep really asks is whether row and anchor give the body the same
    ZERO, and a datum's ``y_zero`` is +5 … +10 m by construction.  Kept,
    X-Plane drapes the object's ZERO on the ground and its crest stands
    +5 m over it."""
    if anchor is not None and anchor.datum:
        return True
    z_anchor = None if anchor is None else anchor.surface_z
    return (z_row is not None and z_anchor is not None
            and abs(float(z_row) - float(z_anchor)) > tol_m)


def _datum_anchor(body_class: BodyClass, geom: BodyGeometry, surface: Surface,
                  datum: "Datum", authored_agl_m: "float | None" = None
                  ) -> "Anchor | None":
    """§16e: the body anchored ON ITS DATUM — at the station whose ground
    is the MEDIAN of the datum's stations, with ``y_zero = datum.y``.

    Anchoring there puts the authored height ``datum.y`` on the ground at
    that station, which is what both readings ask for; every other point
    of the body then renders its own authored offset from it, and the
    feet land where they may (§16e (2)).  The median station is the same
    reading the retired seat took (``emit/rebake._plate_reading``: "the
    median of the mesh at the band's stations, land only") expressed as a
    POINT rather than as a delta, because a placement is anchored and
    never re-baked.

    A sample ON WATER IS DISCARDED (R12 amendment 1): water is a mesh
    datum at 0.00 and half of OTHH's Bridge_01 stands over the canal.
    The water bit rides the surface callable (``surface.water``, beside
    ``surface.roles`` / ``surface.many``); a caller that hands none in
    reads every sample as land, which is the old behaviour exactly — no
    reading is no evidence.

    §16e (6): AND FOR A DECK TOP THE STATIONS WALK LANDWARD FIRST
    (:func:`_walked_stations`) — the datum is the graded face the deck
    CONNECTS TO, not the bank under its end line.

    ``None`` where no station reads a surface at all: nothing to anchor
    to, and the generic rule then reads as before."""
    water = getattr(surface, "water", None)
    # #1214 round 3, R4 (owner RULINGS 2026-10-22m / 22p): a deck with two
    # END LINES meets the ground AT them — flush at the end nearer its
    # ground, or at its authored clearance where neither end line shows an
    # embankment (``airport/bridge_approach``)
    from .bridge_approach import approach_seat
    seat = approach_seat(datum, surface, origin=(geom.origin_lat, geom.origin_lon),
                         authored_agl_m=authored_agl_m, tops=datum.tops or None)
    if seat is not None:
        return Anchor(body_class, seat.lat, seat.lon, seat.surface_z - seat.zero,
                      seat.reason, seat.surface_z, datum=True)
    stations, walked = _walked_stations(datum, surface, water)
    zs: list[tuple[float, float, float]] = []
    wet = off = 0
    for la, lo in stations:
        z = surface(la, lo)
        if z is None:
            off += 1
            continue
        if water is not None and water(la, lo):
            wet += 1
            continue
        zs.append((float(z), float(la), float(lo)))
    if not zs:
        return None
    zs.sort()
    z, la, lo = zs[len(zs) // 2]
    return Anchor(body_class, la, lo, datum.y,
                  f"§16e {datum.label} datum: the authored y {datum.y:+.2f} at "
                  f"the ground {z:.2f} ({len(zs)} station(s) on land, {wet} on "
                  f"water, {off} off-sheet{walked})", z, datum=True)


def _line_reading(pts: _t.Sequence[tuple[float, float]], surface: Surface,
                  water) -> tuple[list[tuple[float, float, float]], int, int]:
    """One end line's samples: ``(kept, wet, off)`` — the land readings,
    how many stations stood on water and how many off every face."""
    kept: list[tuple[float, float, float]] = []
    wet = off = 0
    for la, lo in pts:
        z = surface(la, lo)
        if z is None:
            off += 1
            continue
        if water is not None and water(la, lo):
            wet += 1
            continue
        kept.append((float(z), float(la), float(lo)))
    return kept, wet, off


def _walked_stations(datum: "Datum", surface: Surface, water
                     ) -> tuple[tuple[tuple[float, float], ...], str]:
    """§16e (6): THE DECK'S END-LINE DATUM IS THE GRADED FACE THE DECK
    CONNECTS TO, NOT THE BANK UNDER THE END LINE (Fable 2026-09-13;
    RULINGS 2026-09-13v).

    ``Bridge_01``'s end lines stand on the canal bank: the mesh reads
    1.89 … 3.23 at one end and 2.55 … 3.96 at the other, the pooled
    median is 3.23, and the deck seated 0.73 m BELOW the road at 3.96
    that drives onto it — a step at the abutment (measured, lane
    ``v2othhdatums``).  So each end line SHIFTS LANDWARD — away from the
    other end, which is the span — one ``step_m`` at a time up to
    ``walk_max_m``, and stops at the first offset where the line has
    left the bank:

    * no station of it reads WATER and none is off every face, AND
    * the line has REACHED GRADED GROUND — either the design surface
      names a FACE ROLE under it (``surface.roles``, the spec's first
      limb: a graded pavement/road face), or the line is LEVEL within
      ``level_tol_m``.

    THE SECOND LIMB IS THE ONE OTHH TAKES, AND IT IS MEASURED, NOT
    ASSUMED: there is NO graded face within 140 m landward of either of
    Bridge_01's ends (894 faces, ``roles_many`` empty at every station
    of every offset out to 140 m), and the DESIGN GROUND the road stands
    on there is the flat 3.96 the other three bridges carry as their own
    ``deck_datum_z``.  The bank is exactly the stretch where the line is
    NOT level: ``end0`` spans 1.34 m at the end line, 1.76 m at 5 m,
    0.44 m at 10 m and 0.00 m (all 3.96) from 15 m; ``end1`` spans
    1.41 / 0.28 / 0.24 / 0.12 and 0.00 m from 20 m.  Walking further
    than the first level line would walk INTO the next canal (``end0``
    is back over water from 85 m), which is why the walk stops at the
    first offset that satisfies it and never at the best of all of them.

    A walk that never satisfies the test keeps the ORIGINAL stations —
    no reading is no evidence, and §16e (2)'s pooled median stands.

    Returns ``(stations, note)``; ``note`` is what the anchor's reason
    prints about the walk."""
    if (not datum.ends or datum.step_m <= 0.0 or datum.walk_max_m <= 0.0
            or len(datum.ends) < 2):
        return (tuple(datum.stations), "")
    # ONE derivation (11j) — and the UNMEMOISED metres-per-degree, for
    # ``bridge_family``'s reason: ``_m_per_deg`` is quantised per 1e-4 deg
    # (exact per key since the 13df chip, but still a different number
    # from the formula at the caller's own latitude), so switching this
    # site to the memo would move every ``authored_offset`` it feeds by
    # microns and break the byte-identity of resources this law does not
    # touch (measured, this lane).
    from .rebake_plan import _mpd, end_line_stations
    roles = getattr(surface, "roles", None)
    mids = [(0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])) for a, b in datum.ends]
    out: list[tuple[float, float]] = []
    walks: list[str] = []
    for i, (a, b) in enumerate(datum.ends):
        base = end_line_stations([(a, b)], datum.step_m)
        ml, mo = _mpd(mids[i][0])
        other = mids[(i + 1) % len(mids)]
        dla = (mids[i][0] - other[0]) * ml
        dlo = (mids[i][1] - other[1]) * mo
        norm = math.hypot(dla, dlo)
        chosen, moved = base, -1.0
        if norm > 1e-6:
            ux, uy = dla / norm, dlo / norm
            w = 0.0
            while w <= datum.walk_max_m + 1e-9:
                pts = tuple((la + ux * w / ml, lo + uy * w / mo)
                            for la, lo in base)
                kept, wet, off = _line_reading(pts, surface, water)
                if kept and not wet and not off:
                    zs = [q[0] for q in kept]
                    level = (datum.level_tol_m > 0.0
                             and max(zs) - min(zs) <= datum.level_tol_m)
                    graded = False
                    if roles is not None:
                        graded = any(roles.roles_many([q[0] for q in pts],
                                                      [q[1] for q in pts]))
                    if level or graded:
                        chosen, moved = pts, w
                        break
                w += datum.step_m
        out.extend(chosen)
        walks.append("-" if moved < 0.0 else f"{moved:.0f} m")
    return (tuple(out), f"; landward walk {' / '.join(walks)}")


# ── the class ────────────────────────────────────────────────────────────

def classify_body(*, skirted: bool, basin_member: bool, line: bool,
                  deck: bool, plate: bool, has_pad: bool) -> BodyClass:
    """§6's class for one body, in the order the spec's own table reads:
    a structure verdict (basin, deck, plate) outranks a shape verdict
    (line, skirt), and a building is a body with a pad and no skirt."""
    if basin_member:
        return BASIN
    if deck:
        return DECK
    if plate:
        return PLATE_ONLY
    if line:
        return LINE_SEGMENT
    if skirted:
        return SKIRTED
    if has_pad:
        return BUILDING
    return OTHER


# ── the anchor ───────────────────────────────────────────────────────────

@_dc.dataclass(frozen=True)
class BodyGeometry:
    """What the rule reads about one body, in one place so the twins can
    build it by hand: per ground-contact component its plan centroid, its
    lowest authored ``y`` and its FEET ``(lat, lon, authored y)``; the
    placement's original anchor; and the body's overall lowest ``y``."""

    parts: tuple[tuple[float, float, float, tuple[tuple[float, float, float], ...]], ...]
    origin_lat: float
    origin_lon: float
    #: per part (parallel to ``parts``) its SOLID: ``(authored top y,
    #: plan area m2, plan span m)`` — ``base_y + Part.height_m``, the
    #: part's area and the longer side of its plan box.  EMPTY where the
    #: plan carries no height, and :func:`roof_on_posts` then reads
    #: nothing (#610)
    solids: tuple[tuple[float, float, float], ...] = ()


def roof_on_posts(geom: BodyGeometry, tol_m: float) -> bool:
    """#610: IS THIS BODY A ROOF CARRIED ON POSTS — a canopy on columns?

    A part with no feet is one the plan judged ELEVATED (RULINGS
    2026-09-09s (2)); :func:`anchor_for` lets it stand in for itself at
    its own base, the pre-09s reading.  On a canopy that stand-in is a
    roof plane, not a ground contact: read as one it spread KCLT's fuel
    canopy over 5.6 m of "terrain" that was its own height, the low-side
    rule took its zero on a beam (y 5.45 over posts at 0), the body read
    elevated and rode a kiosk 40 m away, its posts 2.5-2.7 m over the
    mesh (1.0.392).

    THE SHAPE, read off the parts and nothing else: every footed part is
    a POST — taller than its own plan span — and they reach the roof
    (the tallest post's top within ``tol_m`` of the lowest feetless
    base, and no feetless part below it by more than ``tol_m``); and the
    feetless parts are the ROOF over them — more plan area than all the
    posts together.  A wall with a pane in it, a stack of floors on a
    plinth, a stair or a pane over a pane is not one, and reads as
    before; so does a plan with no heights."""
    if tol_m <= 0.0 or len(geom.solids) != len(geom.parts):
        return False
    posts = [sd for (_la, _lo, y, feet), sd in zip(geom.parts, geom.solids)
             if feet]
    roof = [(y, sd) for (_la, _lo, y, feet), sd in zip(geom.parts, geom.solids)
            if not feet]
    if not posts or not roof:
        return False
    if any(top - y <= span for (_la, _lo, y, feet), (top, _a, span)
           in zip(geom.parts, geom.solids) if feet):
        return False
    top = max(sd[0] for sd in posts)
    low = min(y for y, _sd in roof)
    return (abs(low - top) <= tol_m
            and sum(sd[1] for _y, sd in roof) > sum(sd[1] for sd in posts))


def _all_on_rolled(cands: _t.Sequence[tuple[float, float, float, float]],
                   surface: Surface, roles, rolled_on) -> bool:
    """§17: does EVERY ground contact of this body stand on a face the
    aircraft ROLLS on?

    ``roles`` answers ``roles_many(lats, lons)`` with the senior graded
    face role under each point (:class:`placement_boxes.GradedRoles`) and
    ``rolled_on`` is ``law.tables.rolled_on_roles`` — both CARRIED ON THE
    SURFACE SAMPLER (``surface.roles`` / ``surface.rolled_on``, beside
    ``surface.many``) so that no caller between here and the one place
    that builds the sampler has to grow an argument.  A caller with no
    roles reads FALSE and the low-side rule stands: no reading is no
    evidence.

    Asked ONLY in the low-side branch (LEMD: 782 of 11,133 bodies), which
    is what keeps it off the plan stage's critical path."""
    if roles is None:
        roles = getattr(surface, "roles", None)
    if roles is None:
        return False
    if rolled_on is None:
        rolled_on = getattr(surface, "rolled_on", None)
    if not rolled_on or not cands:
        return False
    got = roles.roles_many([c[0] for c in cands], [c[1] for c in cands])
    return all(r in rolled_on for r in got)


def _deck_own_zero(geom: BodyGeometry, surface: Surface) -> "float | None":
    """RULINGS 2026-09-30g (3): the zero a DECK body's OWN FEET say it
    has — the median over its ground-contact feet of ``surface(foot) -
    y_foot`` (the §17 (2) foot reading).  ``None`` with no foot on the
    surface (no reading is no evidence: the kerb stays merged)."""
    zs: list[float] = []
    for _la, _lo, _by, feet in geom.parts:
        for f in feet or ():
            z = surface(f[0], f[1])
            if z is not None:
                zs.append(float(z) - float(f[2]))
    if not zs:
        return None
    zs.sort()
    n = len(zs)
    return zs[n // 2] if n % 2 else 0.5 * (zs[n // 2 - 1] + zs[n // 2])


def anchor_for(body_class: BodyClass, geom: BodyGeometry, surface: Surface,
               pads: _t.Sequence[PadRing] = (), rims: _t.Sequence[RimRing] = (),
               *, merged_into: str = "", tol_m: float = 0.0,
               roles=None, rolled_on=None, datum: "Datum | None" = None,
               deck_own_ground_m: float = 0.0,
               authored_agl_m: float | None = None) -> Anchor:
    """THE GENERIC RULE (module doc; 11e (2)) for one body.

    ``authored_agl_m`` is the placement's own ``OBJECT_AGL`` lift: a body
    EVERY foot of which stands on water keeps that authored seat
    (:func:`_wet_body_anchor`, #972).

    ``geom.parts`` are its ground-contact components
    ``(lat, lon, base_y, feet)``; ``surface`` the design surface;
    ``tol_m`` the admission (``[placement] split_tol_m``) — a body with no
    ground-contact vertex whose surface reads within it of the body's own
    ZERO PLANE anchors at its low-side foot and says so in
    :attr:`Anchor.reason`, carrying the residual.

    ``datum`` is §16e's: a crest plate or a deck top, read FIRST and
    from the member's own stations (:func:`datum_of`,
    :func:`_datum_anchor`).

    ``pads`` are WIRED for §16d (6): where a body's ground contacts lie
    MOSTLY inside one emitted `building` pad, only the contacts ON that
    pad are read (:func:`pad_majority`) — the apron a footprint spills
    onto is not the body's ground.  The per-class table the pads once
    served is superseded.  ``rims`` are WIRED for the BASIN class (§14 (2)): the
    interior of the body's own ring is excluded from its anchor search
    and the anchor goes to the RIM, where the object's zero is
    (:func:`_basin_rim_anchor`).  An 11a DECK is still the one body with
    no anchor of its own (merged into the building it abuts).

    The returned :attr:`Anchor.offset` is ``(0, y_zero, 0)`` in the y axis
    only — the plan half (``anchor_x``, ``anchor_z``) is the AUTHORED
    position of the anchor point, which only the caller holding the
    authored frame can spell, and it fills that in before handing the cut
    to the writer."""
    # §16e: THE DATUM IS READ FIRST, and it needs nothing from the parts:
    # a crest plate and a deck top are heights the law puts AT the ground
    # at stations of their own, and the body's own feet are the thing
    # they are NOT read from.  It outranks the basin branch on purpose —
    # §16e (1) keys on ``plate_y``, never on the classification: OTHH's
    # tunnel walls classify BASIN (they stand inside their own emitted
    # ``tunnel_wall`` ring) and §14 (2)'s rim anchor, written for a floor
    # plate authored -depth, stood their crests +5 … +20 m over the rim.
    if datum is not None and datum.stations:
        a = _datum_anchor(body_class, geom, surface, datum, authored_agl_m)
        if a is not None:
            return a
    if not geom.parts:
        return Anchor(body_class, geom.origin_lat, geom.origin_lon, 0.0,
                      "no ground-contact component: the placement's own anchor",
                      surface(geom.origin_lat, geom.origin_lon))
    if body_class == DECK:
        z = surface(geom.origin_lat, geom.origin_lon)
        # RULINGS 2026-09-30g (3): THE KERB IS MERGED ONLY WHERE ITS OWN
        # FEET AGREE.  A deck whose own ground-contact feet read a zero
        # (median of ``surface(foot) - y_foot``) more than
        # ``deck_own_ground_m`` (``[cockpit] visual_m``) from the abutting
        # building's is NOT merged: it seats on its own ground by the
        # generic rule below.  HECA's ``T23/T3_road`` took the unit
        # origin's 108.53 over feet reading 93-98 and stood +12-14 m,
        # carrying its riders (``small_sign``, ``palm``) with it.
        own = _deck_own_zero(geom, surface) if deck_own_ground_m > 0.0 \
            else None
        if z is None or own is None or abs(own - float(z)) <= deck_own_ground_m:
            return Anchor(DECK, geom.origin_lat, geom.origin_lon, 0.0,
                          f"kerb (merged into {merged_into or 'the abutting building'})", z)
    if body_class == BASIN and rims:
        a = _basin_rim_anchor(geom, surface, rims)
        if a is not None:
            return a

    wet = _wet_body_anchor(body_class, geom, surface, authored_agl_m, tol_m)
    if wet is not None:
        return wet
    # #610: A ROOF ON ITS POSTS IS NO ANCHOR.  The pick below lets a
    # feetless part stand in at its own base; where that is the part it
    # lands on and the body is a roof carried on posts
    # (:func:`roof_on_posts`), it is re-taken from the posts' feet alone.
    # Every other body reads exactly as before.
    a = _generic_anchor(body_class, geom, surface, pads, tol_m, roles,
                        rolled_on, False)
    if (roof_on_posts(geom, tol_m)
            and any(not feet and (la, lo, base_y) == (a.lat, a.lon, a.y_zero)
                    for la, lo, base_y, feet in geom.parts)):
        a = _generic_anchor(body_class, geom, surface, pads, tol_m, roles,
                            rolled_on, True)
    return a


def _all_on_water(feet: _t.Sequence[tuple], surface: Surface) -> bool:
    """Does EVERY foot ``(lat, lon, ...)`` stand on DRAWN WATER (the water
    bit riding the surface callable as ``surface.water``, R12 amendment 1)?
    A surface without the bit, no foot, or a foot off every face is no
    evidence: ``False``.  #972's wet-body seat reads it."""
    water = getattr(surface, "water", None)
    if water is None or not feet:
        return False
    return all(surface(f[0], f[1]) is not None and water(f[0], f[1])
               for f in feet)


#: the most plan boxes :func:`box_points` reads (strided past it)
WATER_BOXES_MAX = 64


def box_points(boxes: _t.Iterable[_t.Sequence[float]]) -> list[tuple[float, float]]:
    """The corners and centre of each plan box ``(lat0, lon0, lat1, lon1)``
    — a body's plan read part by part (its part boxes), never through one
    hull, which for a rotated slab reaches ground the body does not cover
    (PAKT's 110 m float-dock deck at 43 deg: its hull takes in the shore)."""
    bs = list(boxes)
    step = max(1, len(bs) // WATER_BOXES_MAX)
    out: list[tuple[float, float]] = []
    for q in bs[::step]:
        la0, lo0, la1, lo1 = (float(v) for v in q)
        out += [(la0, lo0), (la0, lo1), (la1, lo0), (la1, lo1),
                (0.5 * (la0 + la1), 0.5 * (lo0 + lo1))]
    return out


def _water_samples(pts: _t.Iterable[_t.Sequence[float]], surface: Surface
                   ) -> list[tuple[float, bool]]:
    """``(z, on water)`` at each point ``(lat, lon, ...)`` that reads a
    surface; the surface must carry ``.water``."""
    water = surface.water
    out = []
    for q in pts:
        z = surface(q[0], q[1])
        if z is not None:
            out.append((float(z), bool(water(q[0], q[1]))))
    return out


def water_level_under(pts: _t.Iterable[_t.Sequence[float]], surface: Surface
                      ) -> "float | None":
    """#1896: the level of the DRAWN WATER under a body — the median height
    of its plan points ``(lat, lon, ...)`` that stand on water
    (``surface.water``); ``None`` where none does or the surface carries no
    water bit.  The mesh levels water to one datum (sea 0.00, a lake its
    mean), so the median is it."""
    if getattr(surface, "water", None) is None:
        return None
    zs = sorted(z for z, wet in _water_samples(pts, surface) if wet)
    return zs[len(zs) // 2] if zs else None


def hangs_over_water(feet: _t.Sequence[tuple], surface: Surface, zero: float,
                     gap_m: float, plan_pts: _t.Sequence[_t.Sequence[float]] = ()
                     ) -> bool:
    """#1896: would a body seated at ``zero`` HANG OVER WATER?  True where
    drawn water lies under it, NOTHING under it — no ground-contact foot
    ``(lat, lon, authored y)`` and no point of its plan ``plan_pts`` (its
    written geometry's samples, or :func:`box_points` of its part boxes) —
    stands more than ``gap_m`` over that water's level (a water triangle,
    or ground the mesh keeps at the water's level), and at ``zero`` every
    foot stands more than ``gap_m`` above the surface under it
    (``zero + y - surface > gap_m``).

    Water is a datum, not ground (R12 amendment 1): such a body has nothing
    under it but the water.  PAKT's float-dock deck, pulled by box proximity
    to the shore unit's 5.68, stood 6.0-6.5 m over Tongass Narrows with
    every point of its plan at the water's level.  A pier's piles, a
    seawall's footing or anything authored INTO the water reaches the
    surface at that zero; a body with land under any part of its plan (an
    island's quay, a bridge reaching its banks) has ground: neither hangs,
    and both stay with their group where the author placed them (owner
    RULINGS 2026-11-13r).  The cheap test (every foot clear) runs before the
    water is read."""
    if gap_m <= 0.0 or not feet or getattr(surface, "water", None) is None:
        return False
    for f in feet:
        z = surface(f[0], f[1])
        if z is None or float(zero) + float(f[2]) - float(z) <= gap_m:
            return False
    got = _water_samples(list(feet) + list(plan_pts), surface)
    wet = sorted(z for z, w in got if w)
    if not wet:
        return False
    level = wet[len(wet) // 2]
    return max(z for z, _w in got) <= level + gap_m


def _wet_body_anchor(body_class: BodyClass, geom: BodyGeometry,
                     surface: Surface, authored_agl_m: float | None,
                     tol_m: float = 0.0) -> Anchor | None:
    """#972 (owner 2026-10-19: the pack's seawall "should be seated so the
    top is < 1 m above the solved terrain"): A BODY STANDING IN WATER KEEPS
    ITS AUTHORED SEAT.

    Water is a mesh datum, not ground (R12 amendment 1, which §16e's
    stations already read): a footing authored under the water line reads
    the WATER SURFACE as its ground, and the generic rule then lifts the
    whole body by its submerged depth.  VHHH's ``tunnel/sea.obj`` — the
    island's seawall, feet at y -23.5 under the sea — stood its crest
    20.6 m over the island (median over land) that way; its authored
    seat (``OBJECT_AGL`` -4.4 at its origin on the island) puts the crest
    -0.01 m from the land beside it.

    So where every ground-contact foot stands on water, nothing on the
    body witnesses the ground, and the pack's own seat is the one reading:
    the anchor is the placement's origin and ``y_zero = -agl``, which
    renders the object exactly where its author put it.  The anchor is a
    DATUM (an authored height, §16e's flag): its ``y_zero`` is the lift by
    construction, so it is never read as elevated, tilted or kept.  ``None`` — the
    rule reads as before — when the surface carries no water bit, any
    foot stands on land, the origin reads no surface or is itself water,
    or no lift is handed in.

    #1908: ... or the authored seat stands a foot OVER the water it
    stands in, by more than ``tol_m``.  The seat is the author's only
    where it is the author's: ENTC's ``ALS.obj`` is an ``OBJECT_MSL`` row
    the plan reads at agl 0 on its origin, on land 6.5 m over the sea,
    and that "authored seat" stood its masts in the sea 6.3 m over the
    water.  A footing in the air over water is never authored; the
    generic rule then reads the water line, as before #972."""
    water = getattr(surface, "water", None)
    if water is None or authored_agl_m is None:
        return None
    feet = [f for _la, _lo, _by, fs in geom.parts for f in fs or ()]
    if not _all_on_water(feet, surface):
        return None
    z = surface(geom.origin_lat, geom.origin_lon)
    if z is None or water(geom.origin_lat, geom.origin_lon):
        return None
    zero = float(z) + float(authored_agl_m)
    if any(zero + float(f[2]) - float(surface(f[0], f[1])) > tol_m for f in feet):
        return None
    return Anchor(body_class, geom.origin_lat, geom.origin_lon,
                  -float(authored_agl_m),
                  f"every foot ({len(feet)}) stands on water: the authored seat "
                  f"(agl {float(authored_agl_m):+.2f} at the origin, #972)", z,
                  datum=True)


def _generic_anchor(body_class: BodyClass, geom: BodyGeometry,
                    surface: Surface, pads: _t.Sequence[PadRing], tol_m: float,
                    roles, rolled_on, skip_standins: bool) -> Anchor:
    """THE GENERIC RULE's own pick (11e (2)) over the body's ground
    contacts: every part's feet, and a part with none standing in at its
    own base unless ``skip_standins`` (#610, :func:`anchor_for`)."""
    # every GROUND-CONTACT VERTEX of the body (a part with no feet stands
    # in for itself at its own base), read against the design surface
    cands: list[tuple[float, float, float, float]] = []
    standins: set[tuple[float, float, float, float]] = set()
    for la, lo, base_y, feet in geom.parts:
        if skip_standins and not feet:
            continue
        for f in (feet or ((la, lo, base_y),)):
            z = surface(f[0], f[1])
            if z is not None:
                cands.append((float(f[0]), float(f[1]), float(f[2]), float(z)))
                if not feet:
                    standins.add(cands[-1])
    if not cands:
        la, lo, y = _lowest_part(geom)
        return Anchor(body_class, la, lo, y,
                      "no design surface under any foot: the lowest component",
                      None)
    # the body's ZERO PLANE in world height, and the vertex whose GROUND
    # is at it.  The tie (a body every foot of which reads the same plane
    # — the common case) goes to the foot whose authored y is nearest the
    # object's own zero, then to the southern/western one, so the rule is
    # deterministic over a pack.
    # §16d (6): A BODY ANCHORS ON THE PAD IT STANDS ON.  The contacts
    # that spilled onto the apron are not this body's ground, and reading
    # them is what spread KCLT's terminal over 13 m.
    on_pad = ""
    _pad = pad_majority(cands, pads)
    if _pad is not None:
        _on = [c for c in cands
               if pad_contains(_pad, c[0], c[1])]
        if _on:
            cands = _on
            on_pad = f" on pad {_pad.ref}"
    zero = _median(tuple(z - y for _la, _lo, y, z in cands))
    best = min(cands, key=lambda c: (round(abs(c[3] - c[2] - zero), 6),
                                     round(abs(c[2]), 6), c[0], c[1]))
    # THE RESIDUAL IS THE ZERO-PLANE SPREAD -- "TERRAIN SPREAD", never
    # "authored relief" ((E), owner RULINGS 2026-09-12ap).  It is the
    # spread of ``surface(foot) - authored y`` over the body's ground
    # contacts: what the DESIGN SURFACE does under a body whose own feet
    # are a rigid frame.  A body authored dead flat on a 1 m slope has a
    # 1 m residual and no authored relief at all, and printing it as the
    # model's relief sent 12ao's own attribution table the wrong way.
    # THE RESIDUAL IS THE BODY'S OWN SPREAD, not the anchor's distance to
    # the median: with an odd number of ground contacts some vertex always
    # attains the median exactly, so "the minimum is above the tolerance"
    # would fire on nothing but even counts.  What 11e (2) names — "no
    # such point ... (authored relief beyond its skirt)" — is a body that
    # has no ONE zero plane: some ground contact stands further than
    # ``tol_m`` from the anchor's.
    z_best = best[3] - best[2]
    residual = max(abs(z - y - z_best) for _la, _lo, y, z in cands)
    if tol_m > 0.0 and residual > tol_m:
        # §17 / owner RULINGS 2026-09-12am (2): A BODY WHOSE EVERY FOOT
        # STANDS ON ROLLED-ON PAVEMENT KEEPS THE MEDIAN.  The low-side
        # foot buys ZERO FLOAT at the low corner and pays the body's whole
        # relief as float at the high one; where the aircraft rolls, the
        # bar is 0.05 m and the pavement is graded flat to 1.5 %, so the
        # relief is small and SHARED: 5 cm of burial one side and 5 cm of
        # float the other reads better than 10 cm of float on the high
        # side.  Measured on the 1.0.320 LEMD frame before adopting
        # (§17 MEASURED): over the 309 bodies whose feet all stand on
        # pavement, the worst foot per body summed 168.8 -> 123.7 m.
        # Off pavement the low-side rule stands unchanged — 11e (2)'s
        # reading, where the eye and not the wheel is the judge.
        if _all_on_rolled(cands, surface, roles, rolled_on):
            return Anchor(body_class, best[0], best[1], best[2],
                          f"median foot: every foot on rolled-on pavement "
                          f"(§17, motion; terrain spread {residual:.2f} m)"
                          + on_pad,
                          best[3])
        # 11e (2): authored relief beyond the body's skirt — no point on
        # the footprint stands where the surface equals the zero
        low, tied = _low_side_foot(cands, standins)
        tie = (f"; {tied} contact heights tie on its ground (#1086)"
               if tied > 1 else "")
        return Anchor(body_class, low[0], low[1], low[2],
                      f"low-side foot (no point within {tol_m:g} m of the body's "
                      f"zero plane: terrain spread {residual:.2f} m{tie})"
                      + on_pad, low[3])
    return Anchor(body_class, best[0], best[1], best[2],
                  "surface at the body's zero" + on_pad, best[3])


def _low_side_foot(cands: _t.Sequence[tuple[float, float, float, float]],
                   standins: _t.Container[tuple[float, float, float, float]]
                   ) -> tuple[tuple[float, float, float, float], int]:
    """11e (2)'s LOW-SIDE FOOT over ``(lat, lon, y, z)`` contacts, and how
    many distinct authored heights tie on its ground (1: no tie to
    decide).  Ground is compared at 1e-6 m, as the best-foot key is: on a
    flat pad the "lowest" ground otherwise differs by float noise
    (~1e-16) and a re-triangulation flips the seat.

    A tie goes to the HIGHEST REAL FOOT (owner #1086, 2026-10-20: "seated
    on its highest foot, so nothing floats" -- the deeper tied footings
    bury), then to the southern/western one.  A STAND-IN -- a footless
    part's own base, in ``standins`` -- is not a foot: it never wins a tie
    over one, and among stand-ins alone the LOWEST base seats the body
    (as :func:`_lowest_part` does).  Measured on OTHH before ruling the
    stand-ins out: the highest tied contact of TerminalRoads_03_003 b0 is
    a deck part's base at y +8.25 and Terminal_Interior_8_4 b0's one at
    +39.9, which would have buried those bodies 9.7 m and 36 m."""
    def key(c):
        si = c in standins
        return (round(c[3], 6), si, c[2] if si else -c[2], c[0], c[1])

    low = min(cands, key=key)
    tied = len({round(c[2], 6) for c in cands
                if round(c[3], 6) == round(low[3], 6)})
    return low, tied


def _basin_rim_anchor(geom: BodyGeometry, surface: Surface,
                      rims: _t.Sequence[RimRing]) -> Anchor | None:
    """§6's BASIN row, WIRED (§14 (2); the ``rims`` argument was accepted
    and unused until 11v attributed the owner's "seated too low" read to
    exactly that).

    A basin object's zero IS THE RIM: the pit is cut to the object's own
    depth (10ba), its floor plate is authored ``-depth`` and its parapet
    ``+2.99``, and the wall must stand ABOVE the apron it rings.  Every
    ground-contact vertex the generic rule can see stands INSIDE the
    trench, on the floor — so the generic rule anchors the object down
    there and the parapet lands BELOW the rim (measured at LEMD: 1.35 m
    below for ``LEMD37`` b1).  The interior of the body's OWN ring is
    therefore excluded from the anchor search, and the anchor is the
    emitted rim ring's vertex nearest the body in plan, with
    ``y_zero = 0``: the object's own zero goes at the rim, its floor
    plate ``depth`` below it and its parapet its authored height above.

    ``None`` when the body stands inside no emitted ring — nothing to
    anchor to, and the generic rule then reads as before."""
    lowest = min(geom.parts, key=lambda q: q[2])
    ring = ring_of_part(rims, lowest[0], lowest[1], lowest[3])
    if ring is None:
        return None
    # §6 reads the rim vertex "nearest the ORIGINAL anchor" — the
    # placement's own row point, not the body's centroid — and that is
    # what makes a basin authored as SEVERAL resources on one row take
    # ONE zero: LEMD's pit is `Ground-FSX-LEMD36`, `-LEMD37` and
    # `T4STower-SWbaume`, and the emitted ring is not level (597.14 to
    # 597.86), so a per-body nearest vertex gave the three files three
    # zeros 0.49 m apart.  One row, one rim vertex, one zero.
    la, lo = rim_point(ring, geom.origin_lat, geom.origin_lon)
    return Anchor(BASIN, la, lo, 0.0,
                  f"basin rim ({ring.ref}): the object's zero is the rim",
                  surface(la, lo))


def rim_point(ring: RimRing, lat: float, lon: float) -> tuple[float, float]:
    """The point a basin object's zero is read at (§14 (2)): the ring
    vertex nearest the placement's ORIGIN ``(lat, lon)`` (the row point,
    so the resources of one row take one zero), stood off the wall band
    by :func:`rim_anchor_point`.  The one reading the body's rim anchor
    and its unit's datum (``zero_level_seat.rim_unit_zero``) share."""
    ml, mo = _m_per_deg(lat)
    i = min(range(len(ring.ring)),
            key=lambda j: (round(((ring.ring[j][0] - lat) * ml) ** 2
                                 + ((ring.ring[j][1] - lon) * mo) ** 2, 6),
                           ring.ring[j][0], ring.ring[j][1]))
    return rim_anchor_point(ring.ring, i)


def rim_anchor_point(ring: _t.Sequence[tuple[float, float]], i: int,
                     standoff_deg: float = _TOL_DEG) -> tuple[float, float]:
    """ISSUE #527 (spec §14 (2) (b)): THE RIM ANCHOR STANDS CLEAR OF THE
    WALL BAND.  The anchor was ring vertex ``i`` itself; the DSF writer
    requantises every coordinate to its 16-bit pools (up to ~0.05 m),
    and a row that lands INSIDE the ring sits on the mesh wall band —
    4.7 / 13.6 m of fall in 0.7 m — so two of OTHH's pit bodies read
    3.73 / 3.81 where the plan said 3.96.  The point returned is the
    vertex pushed ``standoff_deg`` (the writer's own round-trip
    tolerance ``model.placement.TOL_DEG``, ~4 quanta, ~0.2 m) along the
    ring's OUTWARD bisector at that vertex — outward is away from the
    pit: the surrounding grade, under every §47 (3) reading of where the
    band lies.  The ONE site for every basin anchor (§14 (2)'s vertex
    and §14a (1)'s arc point).  A degenerate vertex (no distinct
    neighbours) is returned as it is."""
    n = len(ring)
    v = ring[i]
    if n < 3:
        return v
    ml, mo = _m_per_deg(v[0])
    a, b = ring[(i - 1) % n], ring[(i + 1) % n]
    # unit vectors (metres) to the two neighbours; their mean points INTO
    # the polygon at a convex vertex and out of it at a reflex one
    def _unit(q):
        dx, dy = (q[0] - v[0]) * ml, (q[1] - v[1]) * mo
        d = math.hypot(dx, dy)
        return (dx / d, dy / d) if d > 1e-9 else None
    ua, ub = _unit(a), _unit(b)
    if ua is None or ub is None:
        return v
    bx, by = ua[0] + ub[0], ua[1] + ub[1]
    if math.hypot(bx, by) < 1e-9:              # collinear: the edge normal
        bx, by = -ua[1], ua[0]
    d = math.hypot(bx, by)
    bx, by = bx / d, by / d
    # stand off by the tolerance IN EACH AXIS: the longer of the two
    # axis distances the writer may move the row, as a metre length
    step = standoff_deg * max(ml, mo)
    cand = (v[0] + bx * step / ml, v[1] + by * step / mo)
    if _inside(ring, cand[0], cand[1]):
        cand = (v[0] - bx * step / ml, v[1] - by * step / mo)
    return cand


def _median(xs: _t.Sequence[float]) -> float:
    q = sorted(xs)
    n = len(q)
    return q[n // 2] if n % 2 else 0.5 * (q[n // 2 - 1] + q[n // 2])


def _lowest_part(geom: BodyGeometry) -> tuple[float, float, float]:
    p = min(geom.parts, key=lambda q: q[2])
    return p[0], p[1], p[2]
