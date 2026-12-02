"""STRUCTURE records (M4, plan §1 row 5 "structure constraints") — the
tunnel corridors, road bridge decks and basins the planar map carries
beside its faces, so the constraint generator and the verifier read ONE
record instead of re-deriving the corridor from face rings.

Data only (no shapely, no numpy — ``test_model.py`` enforces it).  Every
coordinate is in the airport frame; every ``s`` is metres along the
ramp axis measured from the mouth (``s = 0`` at the mouth line, growing
OUTWARD, away from the bore).  Values (crest = DEM, mouth datum) are
recorded here exactly as the planar builder sampled them; the generator
turns them into rows and never invents another.

THE MODEL (RULINGS 2026-08-30 canonical mouth; 2026-09-01c/e; 2026-09-03b):
ONE ramp descending the corridor to the mouth line, a ``wall_gap_m``
unowned gap, ONE wall band per side whose crest is the DEM, ONE end cap
across the mouth; the bore under cover is NOT emitted (the covering
surface keeps its own law).  A road bridge deck (2026-08-30c/d/f) severs
the ramp: the stretch under the deck is covered, the cut stays at bore
datum from the mouth to the deck and the climb begins beyond it.
"""
from __future__ import annotations

import dataclasses as _dc
import typing as _t

from .frame import XY

__all__ = ["Deck", "Tunnel", "DeckAnchor", "DeckBridge", "Basin", "Channel", "ChannelWall",
           "ChannelRamp",
           "profile_z", "deck_z_on_faces", "deck_reach", "deck_floor_z", "DECK_GROUND_REF",
           "DECK_APRON_REF", "is_deck_apron_ref",
           "CHANNEL_FLOOR_ROLE", "GENERATED_WITNESS", "is_generated",
           "CHANNEL_WALL_ROLE", "CREST_DESIGN", "CREST_DEM", "SKIRT_ROLE", "OBJECT_FLOOR_REF",
           "OBJECT_FLOOR_WALL_REF"]

#: §45 (8) EMISSION: the channel's floor faces carry ``tunnel_trench``
#: (already an ``emit/graded.FLOOR_ROLES`` member) and its banks the VOID
#: role ``retaining_wall`` — the same two the tunnel and the basin use, so
#: every downstream reader (``rim_runs``, the rim breaklines, the DSF
#: adapter) follows with no edit.  No new role is minted (§45 C15
#: "prefer none").
CHANNEL_FLOOR_ROLE = "tunnel_trench"
CHANNEL_WALL_ROLE = "retaining_wall"
#: §45 (5): the two crest laws.  ``"dem"`` is the BORE's (RULINGS
#: 2026-09-03b, unchanged anywhere); ``"design"`` is the CHANNEL's — the
#: solved surface of the governed cell at the corridor edge.
CREST_DEM = "dem"
CREST_DESIGN = "design"


#: A point this far outside a corridor ring (METRES, the planar frame's
#: default) still reads as under it — ``emit.weld_spacing_m``'s own
#: identity spacing.  A ramp floor face's
#: OWN ring vertices sit exactly on the outline, and the identity grid
#: moves them by up to half a grid step: judged by bare ray casting they
#: would fall arbitrarily one side or the other and take the basin's one
#: depth instead of the deck — a cliff along the ramp's own edge.
_RING_TOL_M = 1.0


def deck_z_on_faces(faces, rings, x: float, y: float,
                    ring_tol: float = _RING_TOL_M) -> "float | None":
    """THE ONE READING of a basin ramp corridor's authored deck elevation
    over a plan point (spec §24 (5), owner RULINGS 2026-09-13g).

    ``faces`` are ``((x, y, z), (x, y, z), (x, y, z))`` deck triangles and
    ``rings`` the corridors' plan outlines, in ONE coordinate system (the
    airport frame in the planar map, longitude/latitude in the published
    sidecar — barycentric weights are affine-invariant, so the same call
    answers in both).  The triangle covering the point is interpolated at
    it; a point inside a corridor ring but off every triangle (the identity
    grid moved a floor vertex off the deck's edge) takes the nearest face's
    plane; a point under no ramp returns ``None`` and the basin's one depth
    stands.

    ``constraints/structures.basins`` states the floor row with this and
    ``verify/structures.basin_floor_at_declaration`` judges the emitted
    floor with it: two copies of this arithmetic is how a stated row and a
    published expectation drift apart, so there is one, here."""
    if not faces:
        return None
    top = None                                    # the highest covering face
    best = None                                   # (distance2, z) off every face
    for tri in faces:
        (x0, y0, z0), (x1, y1, z1), (x2, y2, z2) = tri
        d = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(d) < 1e-15:
            continue
        a = ((y1 - y2) * (x - x2) + (x2 - x1) * (y - y2)) / d
        b = ((y2 - y0) * (x - x2) + (x0 - x2) * (y - y2)) / d
        c = 1.0 - a - b
        if a >= -1e-9 and b >= -1e-9 and c >= -1e-9:
            # THE DECK IS THE TOP of what covers the point: the corridor's
            # faces are read with |n_y| (the codebase's near-horizontal
            # test), so a slab's SOFFIT is in the set beside its deck and
            # the lower of the two must never be the one answered with.
            z = a * z0 + b * z1 + c * z2
            top = z if top is None else max(top, z)
            continue
        cx, cy = (x0 + x1 + x2) / 3.0, (y0 + y1 + y2) / 3.0
        d2 = (cx - x) ** 2 + (cy - y) ** 2
        if best is None or d2 < best[0]:
            best = (d2, (z0 + z1 + z2) / 3.0)
    if top is not None:
        return top
    if best is None or not _in_any_ring(rings, x, y, ring_tol):
        return None
    return best[1]


def _in_any_ring(rings, x: float, y: float, tol: float = 1.0) -> bool:
    """Point in (or within ``tol`` of) any of the plan rings — ray casting,
    no shapely (this module is data only).  ``tol`` is in the rings' OWN
    units: metres in the planar frame, DEGREES against the published
    lon/lat corridor (``verify`` passes the conversion)."""
    for ring in rings or ():
        n = len(ring)
        if n < 3:
            continue
        inside = False
        for i in range(n):
            ax, ay = ring[i][0], ring[i][1]
            bx, by = ring[(i + 1) % n][0], ring[(i + 1) % n][1]
            if (ay > y) != (by > y):
                t = (y - ay) / (by - ay)
                if x < ax + t * (bx - ax):
                    inside = not inside
            if not inside and _seg_dist2(ax, ay, bx, by, x, y) <= tol * tol:
                return True
        if inside:
            return True
    return False


def _seg_dist2(ax: float, ay: float, bx: float, by: float,
               x: float, y: float) -> float:
    dx, dy = bx - ax, by - ay
    d2 = dx * dx + dy * dy
    t = 0.0 if d2 <= 0.0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / d2))
    ex, ey = ax + t * dx - x, ay + t * dy - y
    return ex * ex + ey * ey


def profile_z(profile: "tuple[tuple[float, float], ...]", s: float) -> float:
    """A sunken road's floor at ``s`` along its axis: linear between the
    profile's stations ``(s, z)``, the end values beyond them (RULINGS
    2026-09-08b/c Law B: the floor is the plate's own y per station)."""
    if s <= profile[0][0]:
        return float(profile[0][1])
    if s >= profile[-1][0]:
        return float(profile[-1][1])
    for (sa, za), (sb, zb) in zip(profile[:-1], profile[1:]):
        if sa <= s <= sb:
            f = (s - sa) / ((sb - sa) or 1.0)
            return float(za + (zb - za) * f)
    return float(profile[-1][1])


#: THE UNDERPASS MARK (spec §34 (5) as amended; RULINGS 2026-09-13ai).
#: The prefix of the ``Tunnel.notes`` line the planar stage writes when an
#: ``aeroway`` ``bridge=yes`` way STATED the crossing, naming that way.
#: The constraint generator reads it to put the portal rim on the DECK
#: cell's own solved surface instead of ``DEM(mouth)``, which is the road
#: down in the cutting.  It lives on the RECORD because both layers read
#: it and ``constraints`` may not import ``planar``.
UNDERPASS_NOTE = "underpass under aeroway "

#: RULINGS 2026-11-06c (3): the role of an ENTRANCE face's skirt faces
#: (``planar/entrance_skirt``) -- structure-owned ground no family governs:
#: no rim, no pad, no grade cap (``law/precedence.toml``; the census skips
#: it too)
SKIRT_ROLE = "object_pad"

#: The planar ref of a trench object floor's cut face (``OBJECT_FLOOR_REF +
#: id``) and of the void band round it (``OBJECT_FLOOR_WALL_REF + id``):
#: ``airport/object_floor`` mints them, ``planar/object_floor_cells`` cuts
#: them, ``constraints/object_floor`` pins them (#1903).
OBJECT_FLOOR_REF = "object_floor:"
OBJECT_FLOOR_WALL_REF = "object_floor_wall:"


@_dc.dataclass(frozen=True)
class Deck:
    """A road bridge deck across a ramp (RULINGS 2026-08-30c/d/f/m).
    ``s0 < s1`` is the covered stretch along the ramp axis; ``ring`` the
    deck face's outline; ``datum`` names the level the deck sits at
    (``"dem"`` = terrain deck at road level — the only kind M4 emits,
    a hard-deck object deck being ``"deck_top"``)."""

    ref: str
    way: int
    s0: float
    s1: float
    ring: tuple[XY, ...]
    datum: str = "dem"
    z: float | None = None
    #: spec §33 (4) (owner RULINGS 2026-09-13d item 9): A TERRAIN DECK IS
    #: TIED TO ITS ENDS.  The ground at the mapped way's two ends — the
    #: apron on one side, the road on the other — and the governed cell
    #: standing there (``""`` = bare ground, the DEM).  The deck's datum
    #: is the higher of (trench floor + ``bridge.clearance_m``) and these;
    #: the ramp beneath yields downward.  Empty for an object deck, whose
    #: authored top IS its datum.
    end_z: tuple[float, ...] = ()
    end_ref: tuple[str, ...] = ()
    end_xy: tuple[XY, ...] = ()


@_dc.dataclass(frozen=True)
class Tunnel:
    """One emitted tunnel structure.

    ``axis`` runs from the mouth outward (``axis[0]`` = the mouth line's
    centre); ``half_width_m`` the ramp's half width; ``mouth_dem_z`` the
    DEM at the mouth and ``mouth_z`` the ramp's mouth datum
    (``mouth_dem_z - tunnel.mouth_depth_m``); ``top_s`` where the ramp
    reaches the DEM; ``climb_from_s`` where the climb starts (0, or the
    far edge of the last deck + the gap); ``ramp_refs`` / ``wall_ref`` /
    ``deck_refs`` the face refs the planar map carries for it;
    ``wall_path`` the wall band's centreline as a U (left band from the
    top to the mouth, across the cap, right band back to the top) — the
    crest is the DEM along it (2026-09-03b L1); ``ways`` the OSM bore
    way ids (both carriageways of a dual, 2026-08-31h)."""

    id: str
    ways: tuple[int, ...]
    axis: tuple[XY, ...]
    half_width_m: float
    mouth_dem_z: float
    mouth_z: float
    top_s: float
    climb_from_s: float
    ramp_refs: tuple[str, ...]
    wall_ref: str
    wall_path: tuple[XY, ...]
    decks: tuple[Deck, ...] = ()
    notes: tuple[str, ...] = ()
    #: The top edge reaches the DEM (pinned there); False when a building
    #: pad clipped the ramp short (08-07 ruling 3): the ramp climbs as far
    #: as the pad edge and the pad's face is the portal.
    top_pinned: bool = True
    clipped_by: str = ""
    #: The two end-cap corner points on the band's centreline (left,
    #: right): the mouth datum is their crest's mean minus ``mouth_depth_m``.
    cap_corners: tuple[XY, XY] | None = None
    #: The end cap's centre point on the band's centreline: the MOUTH WALL
    #: NODE of 2026-09-03b — the mouth datum is its crest − mouth_depth_m.
    cap_centre: XY | None = None
    # ── TUNNEL WALL OBJECTS (RULINGS 2026-09-05k-1; ``[tunnel.object]``) ──
    #: ``"osm"`` (a mapped bore) or ``"object"`` (the pack's wall object:
    #: seat = floor, plate = crest, hull = footprint).
    source: str = "osm"
    #: The crest law this tunnel's wall band carries: ``"dem"`` (09-03b,
    #: OSM bores) or ``"plate"`` (``crest_z`` = floor + the plate height).
    crest: str = "dem"
    crest_z: float | None = None
    #: The object corridor's reading: the resource, its placement ids,
    #: the plate height (= depth), the hull's sides, the ends
    #: (``"closed/open"`` from s = 0 outward) and the OSM bore way ids
    #: it replaced.
    resource: str = ""
    objects: tuple[str, ...] = ()
    #: also an OSM bore's own mouth depth where its mouth SLID onto the
    #: road's profile (#1028, ``planar/structure_mouth``); 0 = the bore law's
    depth_m: float = 0.0
    #: The crest plate's height above the seat — the SEAT datum (05n-4:
    #: crest flush at grade); equals ``depth_m`` for a full wall, the
    #: low crest for an EDGE WALL whose depth is the bore law's
    #: (RULINGS 2026-09-06c (2), ``edge_wall``).
    plate_y_m: float = 0.0
    edge_wall: bool = False
    hull_length_m: float = 0.0
    hull_width_m: float = 0.0
    ends: str = ""
    replaced_ways: tuple[int, ...] = ()
    #: The band closes across s = 0 (``capped``) and across the far end
    #: (``far_capped``, a corridor closed at both ends); an open+open
    #: corridor is two capless halves meeting at its midpoint.
    capped: bool = True
    far_capped: bool = False
    # ── ROUND 2 (RULINGS 2026-09-05n; ``plate_datum = "ground"``) ──
    #: The ramp's DESIGN grade: ``min(ramp_max_grade, depth / wall
    #: length)`` for an object corridor (the ramp reaches the ground at
    #: the wall end), ``ramp_max_grade`` for an OSM bore — what
    #: ``ramp_targets`` aims the ramp at.
    design_grade: float = 0.0
    #: The wall length along the axis (the trench inside the walls ends
    #: there; ``top_s − wall_length_m`` is the ramp beyond the walls).
    wall_length_m: float = 0.0
    #: How the mouth was chosen (``"bore"`` / ``"family"`` / ``"closed"``),
    #: and what the far end is (``"open"`` / ``"closed"`` / ``"bore"`` —
    #: a second mouth: the trench is flat at the floor).
    mouth_kind: str = ""
    ground_kind: str = ""
    #: The re-seat the design implies per placement, ``ground − (floor at
    #: the anchor's station + agl + plate)`` (the post-mesh seat measures
    #: the real one); the largest distance any trench vertex stands
    #: OUTSIDE the walls' inner faces (the 05n-2 assertion, expect 0).
    reseat_expect_m: tuple[float, ...] = ()
    trench_outside_max_m: float = 0.0
    #: AUTHORED TO THE CUT (object-placement spec §18 (3)): per placement
    #: of ``objects``, the crest plate's height over the surrounding grade
    #: with the AUTHORED seat — ``(h_cut, h_uncut)``: on the terrain this
    #: corridor cuts under the anchor, and on uncut ground
    #: (``planar/structure_geometry.authored_crest``).
    authored_crest_m: tuple[tuple[float, float], ...] = ()
    #: THE OBJECT'S FOOTPRINT (RULINGS 2026-09-08d c): the walls' plan
    #: union (their OUTER faces) as a ring in frame xy — the plate seat's
    #: stations stand outside it by the identity spacing, whichever side
    #: of the outer face the trench rim is on; empty for an OSM bore.
    footprint: tuple[XY, ...] = ()
    #: #2356: the cut's outline (frame) where the pack may draw faces along it
    #: (``planar/walled_cuts``), ``()`` for any other; ``faced`` a mapped bore
    #: cut face to face (``planar/bore_walls``, #2238)
    outline: tuple[XY, ...] = ()
    faced: bool = False
    #: #2239: the levels of what stands IN the cut of a pack deck's corridor
    #: over the frame's bottom, ``(s0, lift0, s1, lift1)`` along the axis
    #: (``planar/cut_feet``): the floor runs under it, so it never floats
    feet: tuple[float, ...] = ()
    #: THE MOUTH ZONE (#2239 R3, owner 2026-11-27T04:08Z): the square
    #: strip beyond a covered shell's mouths, between its cover's prolonged
    #: sides, that its cut owns past the object's wall line
    #: (``planar/structure_geometry.mouth_zone_of``) -- rings in frame xy;
    #: out of §33 (6)'s scope (``verify/keepout.object_cut_offset``)
    mouth_zone: tuple[tuple[XY, ...], ...] = ()
    # ── THE RAMP LAWS (RULINGS 2026-09-08b/c; spec othh-terminal-ramps-spec.md) ──
    #: ``source`` is ``"door"`` (Law A: the well is the "walls" —
    #: ``wall_length_m`` its reach ⊕ overlaps, ``mouth_z`` the SILL,
    #: ``hull_width_m`` the sill width, the climb beyond at
    #: ``design_grade`` = ``cutout.door.ramp_grade``) or ``"sunken_road"``
    #: (Law B: ``profile`` the plate's own floor per station ``(s, z)`` from
    #: the deep-end cut, pinned by the generator; ``mouth_z`` the floor at
    #: the cut).  Both: ``seat = "none"`` — never plate-seated.
    profile: tuple[tuple[float, float], ...] = ()
    #: A door ramp's ground at the top station and the climb's reach
    #: (``top_s − wall_length_m``: the "small ramp" the owner asked for).
    top_ground_z: float | None = None
    #: §34 (9) THE PINCHED RAMP (owner RULINGS 2026-09-14ak/14am;
    #: ``planar/wall_corridor_ramps.stop_and_steepen``): ``(road ref, span
    #: m, grade)`` when this corridor's climb ENDED at an airside-locked
    #: service road's edge and its cap was LIFTED for that run, else
    #: ``None``.  THE RECORD, never re-derived: the lifted-cap publication
    #: (``pipeline/publication.lifted_caps``) reads THIS, so the judged cap
    #: and the built one are one law (RULINGS 2026-09-12m's class — "a
    #: build steeper than the judged cap mints a violation by
    #: construction").
    pinched: tuple[str, float, float] | None = None
    #: #1343 / RULINGS 2026-10-26k: the pack PORTAL object pinning this
    #: mapped bore's mouth (``airport/portal_objects``), or ``""``; its cut
    #: may stand inside the runway strip keep-out
    portal: str = ""
    #: #1747: the portal is an ENTRANCE object stating the floor ABSOLUTELY
    #: (``Portal.floor_z``): the mouth's floor is pinned at :attr:`mouth_z`,
    #: never tied to the cap by a depth
    portal_floor: bool = False
    #: owner 2026-11-04 (ENTC): a ROOFED portal with a pinned floor stands
    #: with its zero ON that floor — ``(resource, floor z)``, which the
    #: object stage writes as the row's seat (``airport/terrain_shaped.
    #: row_seats``, seat ``"portal floor"``); an ENTRANCE object's face
    #: (#1747) ``(resource, its zero, the bore end xy, reach m)`` — the face
    #: standing within reach of that end is seated with its bottom on the floor
    #: (``airport/entrance_seat``); ``()`` otherwise
    portal_seat: tuple = ()
    #: #1689 R2 A2 / R3: a ROOFED portal seated at its pinned floor -- its
    #: OWN FOOTPRINT's exterior rings (``Portal.footprint``: its solids'
    #: plan, frame metres): the frame its seat leads stands in it
    #: (``terrain_shaped.portal_frame_records``); ``()`` otherwise
    portal_footprint: tuple = ()
    #: RULINGS 2026-11-06c (3): an ENTRANCE face's skirt -- ``(top z, the
    #: level piece's ref, the bank's ref)`` (``planar/entrance_skirt``): the
    #: level piece is held at the face's top, the bank falls to the DEM
    #: (``constraints/entrance_skirt``); ``()`` otherwise
    entrance_skirt: tuple = ()
    #: #1689 R5 S2: a TALL portal's WINGS' level piece -- ``(the portal's
    #: top z, its ref)``: held at that top as the level piece is at the
    #: cover's (``constraints/entrance_skirt``); ``()`` otherwise
    entrance_wing: tuple = ()
    #: RULINGS 2026-11-30h: a HUNG mouth's back -- its plates' triangles
    #: ``((x, y, z) x 3, ...)``, absolute: the skirt's level piece is held on
    #: them (``planar/mouth_back``); ``()`` otherwise
    mouth_back: tuple = ()
    #: #1737: an ENTRANCE face's TOP -- ``(its top plan's rings, top y, top
    #: y - bottom y)`` (``Portal.top_plan``): where airside pavement abuts the
    #: plan, the top is flush with that pavement's SOLVED level, the floor that
    #: level less the face's height and the face's zero that level less its top
    #: y (``constraints/airside_top``); ``()`` for every other mouth
    entrance_top: tuple = ()
    #: owner RULINGS 2026-10-27l / 2026-10-28d: the BACK line of the edge
    #: bridge that pinned this trench (``planar/bridge_span``), or ``()`` —
    #: a terrain deck over it is level with the airside abeam
    #: (``constraints/edge_deck``)
    edge_back: tuple[XY, ...] = ()
    #: the edge bridges this trench meets, ``(object id, seat xy, depth)``
    #: (``planar/bridge_span.EdgeBridge.seat``), its OWN bridge first: the
    #: floor is the seat's solved surface less the depth
    #: (``constraints/edge_floor``) and every one's zero is seated at its
    #: seat (``pipeline/rebake_inputs``; owner sim read 2026-10-28T14:26Z
    #: points 2 / 4)
    edge_seats: tuple[tuple[str, object, float], ...] = ()
    #: a trench SHARED by two edge bridges: the stations ``(s0, s1)`` the
    #: floor runs linearly between, from the first seat's bottom at the
    #: end of its own object to the second's at that object's back
    #: (owner RULINGS 2026-10-28u Q271 (b)); ``()`` otherwise
    edge_floor_s: tuple[float, ...] = ()
    #: those bridges' COVERS (``EdgeBridge.cover``, exterior rings): the
    #: span between the airside edge and each back, held level with the
    #: airside abeam (``constraints/edge_deck``; RULINGS 28d Q212, sim read
    #: 2026-10-28T14:26Z points 4 / 5: "flat ... no gap between them")
    edge_covers: tuple[tuple[XY, ...], ...] = ()
    #: owner RULINGS 2026-10-30a: the HARD-DECK BRIDGE this trench passes
    #: under (``planar/deck_bridge``; its placement id), else ``""``.  Its
    #: ``edge_seats`` are then the deck's two END LINES, A then B — the seat
    #: of each a tuple of stations — and the far deck's two where the
    #: trench runs on to another; ``deck_ring`` is the deck's outline
    deck_bridge: str = ""
    deck_ring: tuple[XY, ...] = ()
    #: owner 2026-11-05 §0.5 (#1331 / #1883): a pack OBJECT cut a co-placed
    #: flag deck stands over (``planar/cut_frame``): ``(deck id, the frame
    #: zero its floor was read at)`` — the deck's zero flush with what it
    #: carries at its end lines; :attr:`mouth_z` is that zero plus the
    #: shell's floor plate.  ``()`` otherwise
    cut_frame: tuple = ()
    #: that deck's authored top (its mean over the two end lines): the
    #: object stage seats its zero at the end lines' solved surface less it
    #: (``pipeline/rebake_inputs._edge_seat_plates``)
    deck_top_y: float = 0.0
    #: that deck's frame models WALLS under it (``DeckBridge.walls``): the
    #: cut is vertical at them; with none it banks (owner 2026-11-03T16:56Z)
    deck_walled: bool = False
    #: #2062 R5 E′1: ``(stop ref, deck object id)`` per stop an object deck
    #: with a bridge read carries over this ramp (``planar/ramp_carry``); the
    #: deck's stack is then kept over the floor (``DeckStack.over_floor``)
    carried: tuple[tuple[str, str], ...] = ()
    #: that deck's floor is the lower level's LADDER, not its frame's bottom
    #: (``DeckBridge.floor_min_m``): the least depth the floor should keep
    #: under the deck.  Such a floor is PINNED before the solve at
    #: :func:`deck_floor_z` (#2072 B1); a solved deck standing closer to it
    #: than this is reported (``publication.tunnel_mouth_depths``), never a
    #: row; ``0.0`` where the frame states the floor
    deck_floor_min_m: float = 0.0
    #: a sunken road's LEVEL FLOOR under a mound (spec
    #: object-gate-member-floors §5): both ends at grade
    level_floor: bool = False
    #: #1939 R2 (a class-K surveyed underpass mouth, ``planar/underpass_mouth``):
    #: the floor along the sheared mouth edge ``(z0, k, a, b)`` -- ``z0 + k .
    #: tau``, ``tau`` the metres from ``axis[0]`` toward ``b`` along the edge
    #: from corner ``a`` to corner ``b``; the ramp is pinned to it there and to
    #: the ground beyond (``constraints/structures``), no station rows.
    #: ``None`` for every other mouth
    survey_floor: tuple | None = None


@_dc.dataclass(frozen=True)
class DeckAnchor:
    """ONE END LINE OF A PACK HARD DECK, ANCHORED BEFORE THE SOLVE (spec
    ``deck-end-anchors-20261103``; owner RULINGS 2026-11-03c): the vertex
    ``v`` where the carried route leaves the deck, held at ``z_m`` — the
    carried route's window-blind profile (``profile_z_m`` there) moved so
    the deck takes its authored grade (``rise_m``, the top's rise from the
    object's first end line to this one) and never tilts.  ``yielding``:
    the pin is minted under the yielding head (Q2 a: inside a threshold's,
    a seam's or a crossing's vertical-curve reach, or a deck grade over
    the family cap) — ``note`` says which.  ``pinned`` is ``False`` where a
    senior pin already holds ``v``.  ``stations`` are the end line's seat
    vertices, ``top_y`` its authored top less the object's first end
    line's (the bottom cancels)."""

    object_id: str
    end: str
    v: int
    stations: tuple[int, ...]
    z_m: float
    top_y: float
    rise_m: float
    family: str
    ref: str
    profile_z_m: float
    yielding: bool = False
    pinned: bool = True
    note: str = ""
    #: how the cut meets this deck (owner 2026-11-03T16:56Z, 2026-11-05T21:31Z):
    #: ``bank`` (the embankments parallel to the cut under it) or ``walls``
    #: (a pack wall under the deck: vertical)
    cut: str = "bank"
    #: the end line's identity on every map: its deck's stations (frame xy,
    #: DeckBridge.seats_a / seats_b) — stage 1's map takes the full
    #: map's anchor by it (model/stage_one.from_full)
    line: tuple[XY, ...] = ()
    #: #2112: the deck PLATE this end line holds (``constraints/deck_lines.
    #: plate_of``): an object in disjoint plates has one zero per plate
    plate: int = 0
    #: owner RULINGS 2026-11-18i (b): a span cut out of a pack deck lying at
    #: grade (``DeckBridge.span_cut``) -- each end line its OWN level, the
    #: span graded between them (``constraints/edge_deck._graded_rows``)
    graded: bool = False
    #: #2241: each station's own top (``top_y``'s frame), aligned with
    #: ``stations``, where the slab falls along the end line
    #: (``constraints/deck_lines.EndLine.tops``); ``()``: ``top_y`` at every one
    station_tops: tuple[float, ...] = ()
    #: #2156 a DECK OVER WATER's landfall (``constraints/water_deck``): the
    #: plate's seat is MSL and stated, so EVERY station is pinned at its own
    #: top, whatever the family, and no solve sets the level
    absolute: bool = False


@_dc.dataclass(frozen=True)
class DeckBridge:
    """ONE PACK DECK PIECE THE AIRPORT'S PAVEMENT DRIVES ACROSS, A MAP
    ENTITY (deck redesign §1; owner RULINGS 2026-10-30a, 2026-11-03c):
    derived ONCE by ``planar/deck_bridge.deck_bridges`` on the full map and
    published as ``PlanarMap.decks`` — the anchors, the deck rows, the
    object stage's plate and stage 1's map read THIS record, never a
    tunnel's copy of it.  Pieces of one object share ``object_id``; the
    object has one zero (30a (1)).  Its plan geometry is
    ``planar/deck_bridge.deck_polygon`` (the model holds no shapely)."""

    object_id: str
    resource: str
    #: every placement of the bridge's frame (the deck's anchor, heading)
    members: tuple[str, ...]
    #: the deck piece's outline (frame xy)
    ring: tuple[XY, ...]
    #: the seat stations of end A and end B (frame xy, on the ring)
    seats_a: tuple[XY, ...]
    seats_b: tuple[XY, ...]
    #: the authored deck top at end A / end B, and the frame's bottom (y)
    top_a: float
    top_b: float
    bottom_y: float
    #: the pre-solve rendered deck top: the estimate a mouth plans from
    deck_z: float
    #: the frame's WALLS under the deck, ``(r_w, n_w, faces, floor)``
    #: (``planar/deck_walls.wall_faces``, RULINGS 2026-10-30f (3); ``floor``
    #: the frame's bottom solids, K2 of kord-trench-frame-spec, absent on a
    #: deck read before it); ``()`` for a deck the pack models no wall under
    walls: tuple = ()
    #: the floor is the lower level's ladder (``planar/deck_bridge.
    #: _road_floor``: the frame stops short of the road), not the object's
    #: own bottom: the least depth the floor keeps under the deck (the
    #: airport's level B, else ``[tunnel] clearance_m``); ``0.0`` otherwise
    floor_min_m: float = 0.0
    #: what states the deck: ``hard_deck`` (an ``ATTR_hard_deck`` /
    #: signature plate, or an ``ATTR_hard`` plate: owner 2026-11-05T21:31Z)
    witness: str = "hard_deck"
    #: the deck's family, from the most senior route it carries: ``runway``
    #: where a runway axis crosses it, ``taxi`` where row-1202 taxi edges do,
    #: else ``road`` (no apt.dat route: a road or other deck, owner
    #: 2026-11-03T23:02Z) — one per DECK, never voted per end line
    family: str = "taxi"
    #: the CARRIED ROUTE: the apt.dat runway axis, or the row-1202 taxi
    #: edges through the deck run on ~600 m each way (frame xy polyline);
    #: never the map's chain
    route: tuple[XY, ...] = ()
    #: the runway the route is (``""`` for a taxi route)
    route_ref: str = ""
    #: how the cut meets the deck, set once the corridors are cut
    #: (``planar/deck_bridge.with_cuts``): ``none`` (no bore runs under it),
    #: ``bank`` or ``walls`` — the sidecar ``deck_anchors[*].cut``
    cut: str = "none"
    #: #2099 R3 D6: the stations ``(x, y, foot over the floor)`` of the walls
    #: of the deck's MOUTH GROUP (``planar/wing_cut.group_walled``) -- the
    #: walls its ramps are planned on (``planar/deck_bridge.deck_pin``)
    group_feet: tuple = ()
    #: #2099 R3 E2: the road through the deck (a polyline, frame metres) --
    #: the line a wall of its mouth group LINES (``planar/wing_cut.mouth_roads``)
    road: tuple = ()
    #: spec 2123 A3: a GENERATED deck's covered roads, ``(way id, tags,
    #: polyline)`` each -- the ground beside their cut is the taxiway's
    #: (``planar/covered_ground``, #714's reading); ``()`` for a pack deck
    covered: tuple = ()
    #: #2131: the pack pavement over a GENERATED deck's open approaches
    #: (rings, frame metres) -- cut out with its ring
    #: (``planar/deck_generated._approaches``); ``()`` for a pack deck
    approach: tuple = ()
    #: owner 2026-11-17 (KPHX): the pack placements under a GENERATED deck
    #: that only FAKE its cut (drawn under the terrain mesh,
    #: ``planar/deck_pack_cover``), ``(object id, resource, (lon, lat))``
    #: each -- the real cut and the deck replace them, so the pack copy
    #: hides them (``airport/generated_pack.apply_text``)
    hides: tuple = ()
    #: their plans (frame rings): the pads and walls the classification read
    #: off them are no ground once hidden (``planar/deck_pack_cover.
    #: hidden_cells_off``)
    hidden_plans: tuple = ()
    #: #2203 follow-up: the parts a pack bridge piece hidden only piece-wise
    #: keeps DRAWN at its other sites (frame rings, ``planar/deck_takeover.
    #: _with_pieces``) -- bridge solid, never a building: the pads and walls
    #: the classification read off them are no ground either (``planar/
    #: deck_pack_cover.hidden_cells_off``; MEASURED KDFW: 220.obj's north
    #: plate read as a 178.4 m pad over the road it spans, 4.6 m over it)
    kept_plans: tuple = ()
    #: owner 2026-11-19T13:51Z (RULINGS 2026-11-19m (2)): the placement ids
    #: of a pack's WALLED MULTI-BRIDGE FRAME this GENERATED deck takes over
    #: (``planar/deck_takeover``) -- hidden in the pack copy (``hides``) and
    #: read by no planar pass, on either map; ``()`` for every other deck
    replaces: tuple = ()
    #: owner RULINGS 2026-11-18i: a deck piece cut to ONE SPAN of a pack
    #: deck lying at grade elsewhere on the airport's pavement
    #: (``geom/deck_spans``, ``planar/deck_span_cut``): ``(a, b, spans,
    #: cap)`` -- the source piece's axis (frame xy), every span ``(s_a,
    #: s_b)`` along it and the grade a span may take between its end lines
    #: (18i (b)); the object stage keeps those bands of the frame and drops
    #: the rest.  ``()`` for every other deck
    span_cut: tuple = ()
    #: walled-multibridge-frames W7b (RULINGS 2026-11-19m): the trench the
    #: frame models on past this WALLED piece's ends -- ``((u_a, u_b), (s0,
    #: s1))`` per stretch, across / along the walls' road
    #: (``planar/deck_bridge._beyond_stretches``): its floor is the piece's,
    #: its mouth where the frame's floor ends.  ``()`` for every other deck
    beyond: tuple = ()
    #: #2238: the corridor under it runs between faces the pack draws
    #: (``planar/bore_walls``), no bank
    faced: bool = False
    #: #2181 item 1: the generated road bridges (``Airport.road_bridges``
    #: ids) a GENERATED deck carries on its edge (``planar/deck_gen_pairs.
    #: riders``) -- built as part of the deck, never on their own
    riders: tuple = ()
    #: owner 2026-11-19T23:07Z: the cut a GENERATED deck owns
    #: (``model/deck_carve.DeckCarve``, ``planar/deck_carve``) -- its paths,
    #: floor stretches and the surveyed ground along them; ``None`` for a
    #: pack deck or before the full map derives it
    carve: _t.Any = None
    #: owner RULINGS 2026-11-20a (1): ``(id, resource, (lon, lat), m2)`` of
    #: every pack placement still drawing a deck-level top under a GENERATED
    #: deck's footprint after the one decision (``planar/deck_takeover.
    #: _one_decision``) -- a DEFECT the census counts
    #: (``pack_bridge_under_deck``); ``()`` when the decision was clean
    pack_under: tuple = ()
    #: #2241: the driven slab's authored top AT each seat station,
    #: ``(tops along seats_a, tops along seats_b)`` (``planar/deck_end_top.
    #: line_tops``): a slab that falls along its end line is welded station
    #: by station; ``()`` reads ``top_a`` / ``top_b`` at every station
    station_tops: tuple = ()
    #: #2363 R2: the frame's zero STATED before the solve -- the MSL of its
    #: y 0 where a FOOTED frame stands on a surveyed road
    #: (``planar/deck_footing.footed``); its anchors are then absolute
    #: (``constraints/deck_anchor.derive``).  ``None``: the zero is solved
    zero_z: "float | None" = None

    @property
    def depth_a(self) -> float:
        return self.top_a - self.bottom_y

    @property
    def depth_b(self) -> float:
        return self.top_b - self.bottom_y

    @property
    def depth_m(self) -> float:
        return 0.5 * (self.depth_a + self.depth_b)


#: the ref prefix of the ground a hard deck rests on (``planar/deck_bridge.
#: deck_ground``; held flush by ``constraints/edge_deck``)
DECK_GROUND_REF = "deck_ground"

#: the ref prefix of a pack deck's APRON -- the unowned ground outside its
#: end edges, corner to corner (``planar/deck_apron``; #2239 / #2241)
DECK_APRON_REF = "deck_apron"


def is_deck_apron_ref(ref) -> bool:
    """``ref`` names a deck apron face (``deck_apron:<object>[#k]``)."""
    return str(ref or "").startswith(DECK_APRON_REF + ":")


def deck_reach(tn: Tunnel):
    """THE GROUND A HARD-DECK BRIDGE OWNS (owner RULINGS 2026-10-30b /
    30f (3)-(4), #1692): the points whose convex hull it is — the deck's
    ring and every end line station the trench seats on — its own deck's
    and, where the trench runs on under another deck of the frame
    (``planar/deck_bridge.deck_seats``), that deck's too, so the open
    stretch between the two is the bridge's.  A tuple of points (the
    model holds no geometry; consumers take the hull), or ``None`` for a
    trench under no hard deck."""
    if not getattr(tn, "deck_bridge", "") or len(tn.deck_ring) < 3:
        return None
    pts = [tuple(p) for p in tn.deck_ring]
    for _oid, stations, _depth in getattr(tn, "edge_seats", ()) or ():
        pts.extend(tuple(q) for q in stations)
    return tuple(pts)


def deck_floor_z(tn: Tunnel, s: float, tunnels: _t.Sequence[Tunnel] = ()) -> float:
    """THE FLOOR UNDER A HARD DECK AT STATION ``s`` of ``tn``'s axis (#2072
    B1; owner RULINGS 2026-10-28u Q271 (b)): the trench's own floor
    (:attr:`Tunnel.mouth_z`) under its deck; along the open stretch to a
    second deck over the same road (``edge_floor_s`` = ``(s0, s1)``) it runs
    LINEARLY from this floor at ``s0`` to that deck's at ``s1`` -- the floor
    of the trenches under the other deck that seat on this one
    (``tunnels``), so the two halves of the stretch meet at one level.  One
    number for the ramp's target (``planar/structure_geometry.ramp_targets``)
    and the ladder floor's pin (``constraints/structures``)."""
    z0 = float(tn.mouth_z)
    span = tuple(getattr(tn, "edge_floor_s", ()) or ())
    own = getattr(tn, "deck_bridge", "")
    if not own or len(span) != 2 or span[1] - span[0] <= 1e-9:
        return z0
    others = {oid for oid, _st, _d in getattr(tn, "edge_seats", ()) or () if oid != own}
    far = [float(t.mouth_z) for t in tunnels
           if getattr(t, "deck_bridge", "") in others
           and any(oid == own for oid, _st, _d in getattr(t, "edge_seats", ()) or ())]
    if not far:
        return z0
    z1 = sum(far) / len(far)
    t = min(1.0, max(0.0, (s - span[0]) / (span[1] - span[0])))
    return (1.0 - t) * z0 + t * z1


@_dc.dataclass(frozen=True)
class ChannelWall:
    """One SIDE of an open channel (spec §45 (2)/(5)).

    ``shape`` is how the bank between crest and floor is made:
    ``"face"`` — a pack wall face stands here and the bank hides behind
    it at the identity spacing (near-vertical at the face); ``"lidar"`` —
    a credible lidar inset states the bank and it is KEPT (clamped
    monotone crest → floor); ``"bank"`` — neither, so ``[channel]
    bank_slope`` (1:2) runs from crest to floor.  ``crest`` names the
    crest REFERENCE, always :data:`CREST_DESIGN` for a channel: the
    solved surface of the governed cell at the corridor edge, never
    ``DEM(x, y)``.  ``path`` is the crest line in the airport frame and
    ``toe`` the floor-edge line beneath it, station for station."""

    side: str                       # "left" | "right" (the axis's own sense)
    shape: str                      # "face" | "lidar" | "bank"
    crest: str = CREST_DESIGN
    path: tuple[XY, ...] = ()
    toe: tuple[XY, ...] = ()
    witness: str = ""               # the pack resource / inset that stated it


@_dc.dataclass(frozen=True)
class ChannelRamp:
    """An EXIT RAMP of a channel (#2127 R3 §3 Part A): the part of its floor
    a mapped road leaving the channel through a wall climbs on
    (``planar/channel_ramp``).  ``ref`` its floor faces' ref
    (``channel_floor:<k>#r<n>``), ``ring`` its plan, ``outline`` the plan
    the main floor stands back from and the corridor's knife covers (the
    ring ⊕ the wall band, cut off flat at the top line), ``stations`` its
    long section ``(x, y, z)`` bottom first (``geom/channel_declared``),
    ``source`` ``"pack"`` (a member's foot line states it, 16s) or
    ``"law"`` (``[tunnel] ramp_grade``, never over ``ramp_max_grade``), and
    ``way_keys`` the exit ways."""

    ref: str
    ring: tuple[XY, ...]
    outline: tuple[XY, ...]
    stations: tuple[tuple[float, float, float], ...]
    source: str
    way_keys: tuple[tuple[str, int], ...] = ()


@_dc.dataclass(frozen=True)
class Channel:
    """THE OPEN CHANNEL (spec §45; owner RULINGS 2026-09-15i) — a road /
    rail corridor under a STATED CROSSING that keeps its own floor
    through the field.

    Data only, like every record here: ``planar/channel.py`` derives it
    once and ``constraints/channel.py`` + ``verify/channel.py`` READ it.
    Neither re-derives the corridor (the defect class this module's
    docstring names).

    ``ways`` the OSM road/rail way ids sharing the corridor (both
    carriageways, the frontage roads, the rail) within ``[channel]
    merge_m``; ``axis`` the merged centreline through the field, ``s``
    growing from the field ENTRY (unlike a ``Tunnel``, whose ``s`` grows
    outward from a mouth — a channel has no mouth, §45 (6));
    ``profile`` the FLOOR as ``(s, z)`` stations and ``widths`` the
    half-width as ``(s, half)``; ``decks`` the crossings (``Deck``
    records with ``datum = "design"``, §45 (4): the neck's faces keep
    their airside role and law); ``walls`` one :class:`ChannelWall` per
    side; ``ends`` the two stations where the corridor leaves the
    airside pavement union ⊕ ``mouth_standoff_m`` (beyond them §37
    governs and the floor rejoins the road's own profile at
    ≤ ``ramp_max_grade``); ``witnesses`` each identification witness by
    NAME (§45 (1): "Each witness is recorded on the record by name");
    ``datum_source`` which of §45 (3)'s three the floor came from —
    ``"pack"`` (i), ``"lidar"`` (ii) or ``"clearance"`` (iii) — so a
    ``--refresh-data dem`` moving a site from (iii) to (ii) is visible in
    the report with no law change."""

    id: str
    ways: tuple[int, ...]
    axis: tuple[XY, ...]
    profile: tuple[tuple[float, float], ...]
    widths: tuple[tuple[float, float], ...] = ()
    decks: tuple[Deck, ...] = ()
    walls: tuple[ChannelWall, ...] = ()
    ends: tuple[float, float] = (0.0, 0.0)
    witnesses: tuple[str, ...] = ()
    datum_source: str = ""
    #: THE MEMBER WAYS AS ``(feed, id)`` KEYS — what every cross-pass
    #: join uses (``planar/channel_claims.way_key``).  ``ways`` above is
    #: the same ways' plain ids, for the citations and the sidecar; it is
    #: NOT an identity, because the feeds' negative ids collide (owner
    #: addendum 2026-09-15: 8 of 11 LEMD deck ids carry two ways).
    way_keys: tuple[tuple[str, int], ...] = ()
    #: §45 (10)/(11): the corridor's CREST estimate (the DEM's own mean
    #: along the axis) and the pack placements that witnessed it (1) (c).
    #: The crest estimate is what ``object_min_depth_m`` is measured
    #: against when a pass asks whether an object is the channel's own —
    #: a pit BESIDE the corridor keeps its basin (§45 (11)).
    crest_estimate_m: float = 0.0
    witness_ids: tuple[str, ...] = ()
    #: How the width was reached: ``"pack walls (10) (i)"``, ``"lidar
    #: bank toes (10) (ii)"`` or ``"carriageways ⊕ lane_width_m (10)
    #: (iii)"`` — the hole states the CROSSING, never the width.
    width_source: str = ""
    crest: str = CREST_DESIGN
    bank_slope: float = 0.5
    #: §45 (17) THE CHANNEL'S OWN WALL BAND (owner RULINGS 2026-09-15bo):
    #: the plan width of the band between the floor ring and the crest
    #: ring — the bank of (5), never thinner than a bore's ``[tunnel]
    #: wall_gap_m + wall_band_width_m``.  The floor stands this far back
    #: from every airside or adjacent-ground cell AND from every DECK, so
    #: a floor face never shares a vertex with a pavement cell.
    wall_band_m: float = 0.0
    #: The emitted faces' refs (``planar/channel.py`` writes the cells):
    #: the floor ``channel_floor:<k>`` and the void ``channel_wall:<k>``.
    floor_ref: str = ""
    wall_ref: str = ""
    #: The corridor's plan ring (the floor's outline BEFORE the decks are
    #: subtracted) and the crest ring (the corridor ⊕ the banks), in the
    #: frame — what the flat-site region subtracts (§45 (8), C13) and
    #: what the object gates read as "inside an identified corridor"
    #: (§45 (7), C5/C6/C7).
    region: tuple[XY, ...] = ()
    crest_ring: tuple[XY, ...] = ()
    #: The same two in LONGITUDE / LATITUDE — what the SIDECAR publishes,
    #: for the same reason ``Basin.ramp_rings_ll`` exists: the patch's
    #: metres are not the planar frame's, so the published corridor is
    #: carried in the one coordinate system both sides agree on.
    region_ll: tuple[tuple[float, float], ...] = ()
    profile_ll: tuple[tuple[float, float, float], ...] = ()
    notes: tuple[str, ...] = ()
    #: spec object-gate-member-floors §4.3 (a visible cut's channel only):
    #: ``(x, y, z)`` where the crest runs through a LEDGE member's foot —
    #: the crest vertex there is PINNED at the foot (``constraints/channel``)
    #: — and ``(x, y, authored y, placement id, kind)`` per member foot, per
    #: side and station (``planar/channel_depth.VisibleFloor.sides``; the drawn
    #: gate's FEET row)
    ledge_pins: tuple[tuple[float, float, float], ...] = ()
    member_feet: tuple[tuple[float, float, float, str, str], ...] = ()
    #: #2127 R3: the exit ramps, parts of the floor (:class:`ChannelRamp`)
    ramps: tuple[ChannelRamp, ...] = ()

    def floor_z(self, s: float) -> float:
        """The floor at ``s`` along the axis — :func:`profile_z`, the ONE
        reading both the generator's row and the verifier's expectation
        are stated with."""
        return profile_z(self.profile, s)

    def half_width(self, s: float) -> float:
        """The corridor's half-width at ``s`` (§45 (2)); the end values
        beyond the stated stations, exactly as :func:`profile_z`."""
        if not self.widths:
            return 0.0
        return profile_z(self.widths, s)


@_dc.dataclass(frozen=True)
class CutFace:
    """A stretch of a cut's outline along which the pack draws a face (#2356;
    ``planar/cut_lines``): the outline places ``t0`` .. ``t1`` of its first
    and last station (counter-clockwise; past the start when ``t1 < t0``),
    ``closed`` the whole way round; the lines ``face``, ``low`` and ``high``
    (frame metres, the wall on their RIGHT; a closed line repeats its first
    point); the wall's least and median thickness (0 a single face), and how
    far its top stops under the ground at worst."""

    t0: float
    t1: float
    closed: bool
    face: tuple[XY, ...]
    low: tuple[XY, ...]
    high: tuple[XY, ...]
    thickness_min_m: float = 0.0
    thickness_m: float = 0.0
    uncovered_m: float = 0.0
    #: a walled cut's: the parts of ``high`` along which the wall's top reaches
    #: the ground, ``(t0, t1, line)`` each; the rim goes onto no other part
    flush: tuple[tuple[float, float, tuple[XY, ...]], ...] | None = None
    #: how far X-Plane's metres put these lines from the engine's
    shift_m: float = 0.0


@_dc.dataclass(frozen=True)
class WalledCut:
    """A cut of another class than the basins along whose edges the pack
    draws faces (#2356 L4; ``planar/walled_cuts``): the refs of its floor and
    rim faces (a tunnel's are shared: the ``outline`` tells its own), its
    outline (frame, counter-clockwise, open) and the faces' places on it."""

    id: str
    floor_ref: str
    wall_ref: str
    outline: tuple[XY, ...]
    faces: tuple[CutFace, ...]
    #: :attr:`Basin.drawn_faces`
    drawn_faces: tuple[CutFace, ...] = ()


@_dc.dataclass(frozen=True)
class Basin:
    """A below-grade FACILITY derived from the pack's own objects
    (RULINGS 2026-08-26; 2026-09-06b (1)/(3); ``structures.toml [basin]``,
    ``[cutout]``; M4b): the floor face(s) at ``floor_z`` (role
    ``tunnel_trench``, ref ``floor_ref`` / ``floor_ref#j``) — the
    members' floor plates ⊕ ``floor_overlap_m`` — and ONE void face
    (role ``retaining_wall``, ref ``wall_ref``; never a surface) whose
    exterior is the at-grade RIM (inside the shells' footprint by
    ``rim_inset_fraction`` × their thickness, 09-08a;
    the DEM where bare, the governed ground's value where shared — the
    rim LEVEL with the apron, 2026-08-28c item 3).

    ``ring`` is the largest floor face's outline; ``wall_path`` the rim
    ring (ground by station along it); ``region`` the admitted region
    (the shells' footprint below the ground, before the rim gap);
    ``rim_estimate_m`` is ``R_est`` (the median DEM around the region,
    ``rim_sample_step_m`` apart); ``solid_min_z`` the RENDERED elevation
    of the facility's deepest genuine solid (``DEM(anchor) + agl + y``,
    thickness-gated) — the floor itself (``floor_z == solid_min_z``) —
    and ``solid_min_y_m`` the same relative to ``R_est`` (the sidecar's
    ``solid_minimum_y_m``); ``covered_fraction`` the cover reading (the
    pack's own geometry above the contact band over the region —
    reported, never a refusal: 04i); ``anchor_ll`` a representative
    point inside the region.

    THE SEAT (2026-09-06b (3); scoped by RULINGS 2026-09-09ac (2)):
    ``member_ids`` the placements OF the region — every object with a
    witness footprint in it — and ``witness_id`` the one whose own floor
    plate the basin CUT (the deepest genuine solid).  The plate seat is
    the WITNESS's alone: ``plate_y_m`` is its plate y relative to its
    rendered y = 0 plane, ``anchor_inside_floor`` whether ITS anchor
    lies on the floor (it renders ON the trench floor after the mesh),
    and ``seat_expect_m`` the delta the design implies for it (``floor −
    (mesh(anchor) + agl + plate_y)``, the mesh at the anchor predicted
    as the floor inside, the DEM outside) — the post-mesh seat measures
    the real one.  Another member whose plate merely SHARES that
    ``plate_y_m`` is not plate-seated: it seats by its feet like any
    other resource (measured at LEMD: 12 terminal slabs stood 12–17 m
    off their own feet by the family-wide seat)."""

    id: str
    objects: tuple[str, ...]
    floor_z: float
    floor_ref: str
    wall_ref: str
    ring: tuple[XY, ...]
    wall_path: tuple[XY, ...] = ()
    rim_estimate_m: float = 0.0
    solid_min_z: float = 0.0
    solid_min_y_m: float = 0.0
    covered_fraction: float = 0.0
    area_m2: float = 0.0
    anchor_ll: tuple[float, float] = (0.0, 0.0)
    notes: tuple[str, ...] = ()
    #: 04i: the deep floor plates' area inside the ring (the floor
    #: evidence) and the kind — ``"pit"`` (open) or ``"covered pit"``
    #: (cover above the contact band over it; the cover is the object).
    floor_plate_m2: float = 0.0
    kind: str = "pit"
    region: tuple[XY, ...] = ()
    member_ids: tuple[str, ...] = ()
    plate_y_m: float = 0.0
    #: 09ac (2): the deepest member — the basin's own witness resource
    witness_id: str = ""
    anchor_inside_floor: bool = False
    seat_expect_m: float = 0.0
    agl_m: float = 0.0
    #: THE RAMP CORRIDORS (spec §24 (5), owner RULINGS 2026-09-13g): the
    #: basin resource's own DECK geometry climbing from the floor plate to
    #: the rim — one plan ring per corridor (``ramp_rings``) and the deck
    #: faces themselves as ``((x, y, z), (x, y, z), (x, y, z))`` triangles
    #: in the frame (``ramp_faces``).  The floor UNDER a corridor follows
    #: the deck per station (:meth:`deck_z_at`) instead of taking the one
    #: depth: a modelled road ramp is only visible if the terrain under it
    #: climbs with it.  Empty for a basin with no ramp — every OTHH pit.
    ramp_rings: tuple[tuple[XY, ...], ...] = ()
    ramp_faces: tuple[tuple[tuple[float, float, float], ...], ...] = ()
    #: The same two in LONGITUDE / LATITUDE — what the SIDECAR publishes.
    #: The patch's own metres are not the planar frame's (``verify`` builds
    #: its ``xy`` from the sidecar's own origin: measured at LEMD, the T4S
    #: ramp published at frame (−799, 2227) while the floor vertices over
    #: it read (−148, 889)), so the published corridor is carried in the
    #: one coordinate system both sides agree on.
    ramp_rings_ll: tuple[tuple[tuple[float, float], ...], ...] = ()
    ramp_faces_ll: tuple[tuple[tuple[float, float, float], ...], ...] = ()
    #: AUTHORED TO THE CUT (object-placement spec §18 (3)): the witness's
    #: RIM over the ring's ground with the AUTHORED seat (``agl_m``) on the
    #: terrain the floor row cuts under its anchor.  Within ``[basin]
    #: authored_rim_tol_m`` the seat is the author's and is kept
    #: (``pipeline/authored_seats``).  ``None`` for a PLAIN pit (no lift:
    #: the author stated no seat, the floor-plate seat governs as before).
    rim_cut_m: float | None = None
    #: A SPLIT-LEVEL BUILDING'S PIT (``planar/split_level_pit``): the open
    #: sides (frame segments) whose rim the floor follows, and the plate
    #: clearance it states (``None`` = ``[basin] floor_clearance_m``; a
    #: building's lower floor stands ON its floor: 0)
    open_sides: tuple[tuple[XY, ...], ...] = ()
    #: ... the same sides as ``(lat, lon)`` (what the sidecar publishes)
    open_sides_ll: tuple[tuple[tuple[float, float], ...], ...] = ()
    #: ... and its TALL sides (walls down to the lower floor), ``(lat,
    #: lon)``: the terrain outside them is cut down to the lower floor
    closed_sides_ll: tuple[tuple[tuple[float, float], ...], ...] = ()
    clearance_m: float | None = None
    #: ... and its UPPER FORECOURT (#1934 R6, ``airport/split_level_forecourt``):
    #: the outer rings (frame) of the car park in front of its upper walls,
    #: void faces of ``wall_ref`` whose bare vertices stand at the upper floor
    forecourt: tuple[tuple[XY, ...], ...] = ()
    #: THE FACES THE PACK DRAWS ALONG THE CUT (#2356, ``planar/cut_lines``),
    #: and the outline (frame, counter-clockwise) their places run along
    faces: tuple[CutFace, ...] = ()
    #: the same stretches with their lines where X-PLANE draws the faces (its
    #: own metre; the weld alone reads them); empty without such a reading
    drawn_faces: tuple[CutFace, ...] = ()
    outline: tuple[XY, ...] = ()

    def clearance(self, law_clearance_m: float) -> float:
        """The plate clearance this basin states (:attr:`clearance_m`, else
        the law's) -- the ONE reading every consumer takes."""
        return float(law_clearance_m) if self.clearance_m is None else float(self.clearance_m)

    def deck_z_at(self, x: float, y: float) -> float | None:
        """This basin's ramp deck elevation over ``(x, y)``, or ``None``
        where no ramp stands (:func:`deck_z_on_faces`, the ONE reading —
        ``constraints/structures.basins`` states the floor row with it and
        ``verify/structures`` judges the emitted floor against the same
        call on the published faces)."""
        return deck_z_on_faces(self.ramp_faces, self.ramp_rings, x, y)

    def floor_below_rim_m(self, clearance_m: float = 0.0) -> float:
        """THE ONE DERIVATION of how far the trench floor stands under its
        rim (owner RULINGS 2026-09-10ba, 2026-09-11t; spec §22.1c, §24 (2)).

        ``body_depth`` is the facility's own deepest genuine solid under
        ``R_est`` (``-solid_min_y_m``); a record from before that instrument
        (or a fixture stating only floor and R_est) falls back to the
        declared floor under the rim estimate — the same number the long
        way.  ``clearance_m`` (``[basin] floor_clearance_m``) is what the
        terrain drops BELOW the object's floor plate so the plate renders.

        ``constraints/structures.basins`` states the row with it and
        ``pipeline/publication.basin_facilities`` publishes it as
        ``floor_below_rim_m``; the census joins the two.  Two copies of this
        arithmetic is how a published depth and a stated row drift apart —
        there is one, here.  ``0.0`` when the basin evidences no depth at
        all (the caller keeps the absolute pin)."""
        depth = -float(self.solid_min_y_m)
        if depth <= 1e-6:
            depth = float(self.rim_estimate_m) - float(self.floor_z)
        return 0.0 if depth <= 1e-6 else depth + self.clearance(clearance_m)


#: ``DeckBridge.witness`` of a generated deck
GENERATED_WITNESS = "generated"


def is_generated(db) -> bool:
    """A deck ``planar/deck_generated`` generated (no pack placement stands behind it)."""
    return getattr(db, "witness", "") == GENERATED_WITNESS

