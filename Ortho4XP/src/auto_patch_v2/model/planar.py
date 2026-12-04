"""The PLANAR MAP (plan §1 row 4) — faces, edges, vertices, breaklines.

Built ONCE by ``planar/`` (M1) from the airport inputs and the roles;
every later stage reads it, none mutates it.  Shared edges exist once,
so there are no welds, no annuli and no T-vertices BY CONSTRUCTION — the
class the mesh pays for (Appendix B §4) cannot be emitted.

Invariants (checked by :func:`validate`):
  I1  every vertex id is unique and its ``key`` (canonical 11-dp lat/lon
      identity) is unique — two vertices never share a coordinate;
  I2  every edge appears ONCE; ``(a, b)`` with ``a < b``; no self-loop;
      no two edges join the same vertex pair;
  I3  each edge names its left and right face (``None`` = outside the
      map); an edge with two ``None`` faces is an error; an edge with
      equal faces is an error;
  I4  each face's ring is a closed cycle of its own edges; the face is
      on the stated side of every ring edge; each hole likewise;
  I5  every vertex lists ALL faces incident to it (`incident_faces`)
      and that list equals the faces of its edges — a T-vertex (a vertex
      lying on an edge that does not end there) is impossible because a
      vertex on a face boundary must be an endpoint of that face's ring
      edges;
  I6  every breakline is a chain of existing edges (kind ``breakline``
      or ``centerline``), consecutive edges sharing a vertex;
  I7  every vertex has a DEM sample (``dem_z`` not None) — a vertex with
      no DEM is an error at build, never a value the solver invents
      (plan §2).

No shapely / numpy: tuples and dicts.  The producers keep an STRtree and
cached unions beside the map; the map itself is the record.
"""
from __future__ import annotations

import dataclasses as _dc
import enum
import typing as _t

from .frame import XY, Key
from .registries import Registries
from .structures import Basin, Channel, Tunnel

__all__ = ["BEYOND", "NO_SHAPE", "drop_edges", "EdgeKind", "Vertex", "Edge", "Face", "Breakline",
           "ShapeJoint", "PlanarMap", "PlanarError", "validate", "vertex_tier", "level_pad_ref",
           "COLLAR_SUFFIX", "is_collar_ref", "platform_ref_of", "plane_origin_ref", "BLOCK_SEP",
           "STRIP_SUFFIX", "is_strip_ref", "is_bank_ref", "pad_base_ref",
           "KERB_SUFFIX", "kerb_ref",
           "FILL_BANK_PREFIX", "is_fill_bank_ref", "STACK_GROUND_PREFIX",
           "is_stack_ground_ref", "is_stack_apron_ref", "AGP_GROUND_PREFIX",
           "is_agp_ground_ref", "is_agp_bank_ref", "PIT_BANK_PREFIX", "is_pit_bank_ref",
           "block_ref", "unit_ref_of", "block_of", "PLANE_SEP", "plane_ref",
           "plane_of", "FACADE_STRIP_PREFIX", "FACADE_LOT_PREFIX", "CAR_LOT_PREFIX",
           "is_car_lot_ref",
           "is_facade_ref", "is_facade_strip_ref", "facade_strip_host",
           "EDGE_STRIP_PREFIX", "is_edge_strip_ref", "edge_strip_host",
           "FENCE_YARD_PREFIX", "fence_yard_pad",
           "is_late_ref", "GAP_PREFIX", "is_gap_ref", "GAP_APRON_PREFIX",
           "is_gap_apron_ref", "gap_part_kind", "gap_parts_across_knife",
           "gap_step_part", "shares_gap_part",
           "bears_shape",
           "face_edge_ids",
           "face_vertex_set", "gap_follower_faces", "pad_road_faces", "is_lead_face",
           "ROAD_REACH_KEY", "is_road_reach"]

#: unit-platform spec §1 (3): the ref suffix of a platform pad's COLLAR face
#: (``planar/platform.py`` mints it).  ``#`` is the tree's split spelling,
#: so every reader joining a pad on ``ref.split("#")[0]`` reads the collar
#: as the same pad; the readers that must tell the two apart (the plate,
#: the collar rows, ``pad_flat``) ask :func:`is_collar_ref`.
COLLAR_SUFFIX = "#collar"


def is_collar_ref(ref: object) -> bool:
    """Is this face ref a platform COLLAR (unit-platform spec §1 (3))?"""
    return str(ref).endswith(COLLAR_SUFFIX)


#: flat-pad spec v2 §3 (owner RULINGS 2026-09-30y addendum): an apron piece
#: the STAND ZONE of a held block cut out of its apron keeps role ``apron``
#: under ref ``<apron ref>#plateau:<block ref>`` (``planar/pad_cut.
#: plateau_cut``) — every role reader is untouched, the hold reads the mark.
PLATEAU_MARK = "#plateau:"


def plateau_block_of(ref: object) -> "str | None":
    """The held block a PLATEAU apron piece belongs to, else ``None``."""
    r = str(ref)
    i = r.find(PLATEAU_MARK)
    return r[i + len(PLATEAU_MARK):] if i >= 0 else None


#: spec §56 (3) (owner RULINGS 2026-10-07b (4)): the ref suffix of the
#: INTER-BLOCK TERRACE STRIP of a unit cut into flat blocks — the 1:3 bank
#: between two blocks' floors, INSIDE the footprint (``planar/platform.
#: _mint_blocks``; ``<unit>/b<k>#strip``).  It is not a collar: it carries
#: its own rows (``constraints/platform.block_strip_rows``).
STRIP_SUFFIX = "#strip"


def is_strip_ref(ref: object) -> bool:
    """Is this face ref an inter-block terrace STRIP (spec §56 (3))?"""
    return str(ref).endswith(STRIP_SUFFIX)


#: owner RULINGS 2026-11-10a (2) (#1950): a held pad's KERB over a lot at a
#: retaining wall's foot is ``<pad>#kerb#strip`` (``planar/foot_kerb``) — a
#: bank face (:func:`is_bank_ref`) whose ``<pad>#kerb`` is no platform's
KERB_SUFFIX = "#kerb"


def kerb_ref(pad_ref: object) -> str:
    """The face ref of pad ``pad_ref``'s kerb strips."""
    return f"{pad_ref}{KERB_SUFFIX}{STRIP_SUFFIX}"


#: owner RULINGS 2026-10-14n D2 (#709): the ref of an APRON-EDGE SHELF face,
#: ``shelf<k>`` (its bank ``shelf<k>#collar``; ``planar/apron_shelf``).  A
#: shelf is the GROUND under a building's overhang graded to the apron's
#: level — a §20 pad to the solve, never a building pad to the object stage
#: (``airport/placement_read``), which seats the building on it as ground.
SHELF_PREFIX = "shelf"


def is_shelf_ref(ref: object) -> bool:
    """Is this face ref an apron-edge shelf (its flat face or its collar)?"""
    r = str(ref).split("#", 1)[0]
    return r.startswith(SHELF_PREFIX) and r[len(SHELF_PREFIX):].isdigit()


#: the ref spelling of an apron piece the reach-after-pads pass made
#: groundside (``planar.reach_after_pads``); here so a constraint can
#: read it without importing the planar stage.
BEYOND = "#beyond"


def is_bank_ref(ref: object) -> bool:
    """Is this face a 1:3 BANK of a pad — a collar or an inter-block strip?
    The readers that skip one (over every cap by law) skip the other."""
    return is_collar_ref(ref) or is_strip_ref(ref)


#: #1915 (owner RULINGS 2026-11-06a (2)): the face ref of an old-DEM fill's
#: bank piece (``planar/fill_bank``) — graded ground, no zone class
FILL_BANK_PREFIX = "fill_bank:"


def is_fill_bank_ref(ref: object) -> bool:
    """Is this face a piece of an old-DEM fill's bank?"""
    return str(ref or "").startswith(FILL_BANK_PREFIX)


#: #1971 (spec ``interchange-levels-v2-20261113.md`` §3.2): the face ref of
#: a deck stack's own ground (``planar/stack_ground``: its caps, the ground
#: under its decks and the bank to the lidar) — graded ground, no zone class
STACK_GROUND_PREFIX = "stack_ground:"


def is_stack_ground_ref(ref: object) -> bool:
    """Is this face a piece of a deck stack's ground?"""
    return str(ref or "").startswith(STACK_GROUND_PREFIX)


#: #2090 C2 (spec ``2090-agp-group-groundside-spec.md``): the face ref of an
#: AGP follower's ground — ``agp_ground:<group>:<row>:plate#k`` at its
#: ground floor's level and ``:bank#k`` down to the lidar
#: (``planar/agp_ground``) — graded ground, no zone class
AGP_GROUND_PREFIX = "agp_ground:"


def is_agp_ground_ref(ref: object) -> bool:
    """Is this face a piece of an AGP follower's ground (plate or bank)?"""
    return str(ref or "").startswith(AGP_GROUND_PREFIX)


def is_agp_bank_ref(ref: object) -> bool:
    """Is this face an AGP plate's bank (``agp_ground:...:bank#k``)?"""
    return is_agp_ground_ref(ref) and ":bank#" in str(ref)


#: #1949 R3 (spec ``sim-review/1949-R2.md``): the face ref of a walled pit's
#: bank -- ``pit_bank:<floor>:<run>#k`` from its open edge's crest down to
#: the lidar (``planar/pit_bank``) -- graded ground, no zone class
PIT_BANK_PREFIX = "pit_bank:"


def is_pit_bank_ref(ref: object) -> bool:
    """Is this face a piece of a walled pit's bank?"""
    return str(ref or "").startswith(PIT_BANK_PREFIX)


def is_stack_apron_ref(ref: object) -> bool:
    """Is this face a deck end's APRON (``planar/stack_ground``: the plate's
    width beyond an end line, its first sample step held at the plate's
    top)?  Narrow by construction where the road takes the middle of it."""
    return is_stack_ground_ref(ref) and ":apron:" in str(ref)


def platform_ref_of(ref: object) -> str:
    """The PLATFORM face's ref of a collar or strip ref (the ref itself
    otherwise)."""
    r = str(ref)
    for suf in (COLLAR_SUFFIX, STRIP_SUFFIX):
        if r.endswith(suf):
            return r[:-len(suf)]
    return r


def level_pad_ref(ref: object) -> "str | None":
    """THE PAD A FLAT LEVEL IS: its base ref, a surplus piece ``ref#k``
    with it; a strip, collar, bank or kerb is no flat level (a riser
    between levels): ``None``.  Read by the seat (``constraints/
    group_pads``) and the slicer (``planar/low_slices``) alike."""
    head, _sep, tail = str(ref).partition("#")
    return head if not tail or tail.isdigit() else None


def pad_base_ref(ref: object) -> str:
    """THE PAD IS ITS BASE REF: everything before the tree's split
    spelling ``#`` — a surplus piece ``building38#1``, a collar, a strip
    all read as the pad they were cut from.  NOT :func:`platform_ref_of`
    (which keeps a surplus piece's ``#k``); the grammar's one site for the
    join every pad reader used to spell ``ref.split("#")[0]``."""
    return str(ref).split("#", 1)[0]


#: flat-pad spec §2 as ruled 2026-09-30r (Q-111b option (1)): a unit
#: platform CUT into flat blocks carries one ref per block,
#: ``<unit ref>/b<k>`` (its collar ``<unit ref>/b<k>#collar``).  THE
#: GRAMMAR'S ONE SITE: nothing splits on ``/b`` by hand.
BLOCK_SEP = "/b"


def block_ref(unit: str, k: int) -> str:
    """The ref of block ``k`` of the platform unit ``unit``."""
    return f"{unit}{BLOCK_SEP}{int(k)}"


def block_of(ref: object) -> "tuple[str, int] | None":
    """``(unit ref, block index)`` of a block ref (platform or collar),
    ``None`` for any other ref."""
    r = platform_ref_of(ref)
    i = r.rfind(BLOCK_SEP)
    if i <= 0:
        return None
    tail = r[i + len(BLOCK_SEP):]
    if not tail.isdigit():
        return None
    return r[:i], int(tail)


#: base-profile spec §2 (1) (owner RULINGS 2026-10-01f): a unit whose base
#: reads STEPPED mints ONE PAD PER BASE PLANE, each carrying the ref
#: ``<unit ref>/p<k>`` (its collar ``<unit ref>/p<k>#collar``, its flat
#: blocks ``<unit ref>/p<k>/b<j>`` — the block grammar runs INSIDE one
#: plane pad and never across a riser, §2 (1) last sentence).  THE
#: GRAMMAR'S ONE SITE, exactly as :data:`BLOCK_SEP` is: nothing splits on
#: ``/p`` by hand.
PLANE_SEP = "/p"


def plane_ref(unit: str, k: int) -> str:
    """The ref of plane pad ``k`` of the unit ``unit`` (``k`` 0 is the
    ORIGIN PLANE ``p0``, §1 (3))."""
    return f"{unit}{PLANE_SEP}{int(k)}"


def plane_of(ref: object) -> "tuple[str, int] | None":
    """``(unit ref, plane index)`` of a plane-pad ref (the pad, its
    collar, or a block inside it), ``None`` for any other ref.

    Read THROUGH the block grammar: a block of a plane pad
    (``<unit>/p1/b2``) is plane 1 of its unit, so the two separators
    compose and neither reader has to know about the other."""
    r = platform_ref_of(ref)
    b = block_of(r)
    if b is not None:
        r = b[0]
    i = r.rfind(PLANE_SEP)
    if i <= 0:
        return None
    tail = r[i + len(PLANE_SEP):]
    if not tail.isdigit():
        return None
    return r[:i], int(tail)


def plane_origin_ref(ref: object) -> str:
    """The pad a plane pad ``k >= 1`` (or its strip) stands beside — the
    ref before its ``/p<k>`` — and the bank's platform ref otherwise
    (:func:`platform_ref_of`).  The object stage folds a lower level into
    its block here (``airport/placement_read``; RULINGS 2026-10-19ai)."""
    r = platform_ref_of(ref)
    pl = plane_of(r)
    if pl is not None and pl[1] >= 1 and block_of(r) is None:
        return r[:r.rfind(PLANE_SEP)]
    return r


def unit_ref_of(ref: object) -> str:
    """The UNIT ref of a pad face ref: a plane pad's unit, a block's unit,
    a collar's platform, the ref itself otherwise (spec §3 C3, extended
    by base-profile spec §3 C7 — ``/p<k>`` folds exactly as ``/b<k>``
    does, so every reader keyed on the unit ref sees ONE unit and
    ``pad_cluster_mismatch`` cannot report a cluster spanning its own
    plane pads, C25)."""
    pl = plane_of(ref)
    if pl is not None:
        return pl[0]
    b = block_of(ref)
    return b[0] if b is not None else platform_ref_of(ref)

#: Label of a vertex no shape owns (``shape_of_vertex``).  It lives with
#: the RECORD, not with the pass that fills it (``planar/shapes.py`` — which
#: re-exports it): the solve reads shape membership for the per-body datum
#: (RULINGS 2026-09-09v) and may not import ``planar`` (M0 §1's direction).
NO_SHAPE = -1


class EdgeKind(str, enum.Enum):
    """Why an edge exists."""

    BOUNDARY = "boundary"        # a face outline (pavement / pad / zone edge)
    BREAKLINE = "breakline"      # an interior grade break (runway profile station, spine)
    CENTERLINE = "centerline"    # a taxi / runway / road centreline chord
    ZONE = "zone"                # an adjacent-ground zone boundary (zone 1|2, 2|3)


@_dc.dataclass(frozen=True)
class Vertex:
    """One map vertex.  ``key`` is the canonical lat/lon identity (the
    ONLY join key, memory ``canonical-identity-join``); ``xy`` the frame
    position; ``dem_z`` the DEM sample; ``incident_faces`` every face
    touching it (I5)."""

    id: int
    xy: XY
    key: Key
    dem_z: float | None
    incident_faces: tuple[int, ...]


@_dc.dataclass(frozen=True)
class Edge:
    """One map edge, existing once (I2).  ``left_face`` / ``right_face``
    are face ids or ``None`` (outside); left is to the left walking from
    ``a`` to ``b``."""

    id: int
    a: int
    b: int
    left_face: int | None
    right_face: int | None
    kind: EdgeKind

    @property
    def length_key(self) -> tuple[int, int]:
        """The unordered vertex pair."""
        return (self.a, self.b) if self.a < self.b else (self.b, self.a)


@_dc.dataclass(frozen=True)
class Face:
    """One map face.  ``role`` is a registered law role; ``ref`` the input
    id it came from (apt.dat pavement id, OSM way id, building id, or a
    derived name such as ``adjacent_ground:<pavement>:zone2``);
    ``ring`` the outer cycle of edge ids in walking order; ``holes`` the
    inner cycles; ``code_number`` / ``code_letter`` the class the law
    keys by (runway family / taxi family), else ``None``."""

    id: int
    role: str
    ref: str
    ring: tuple[int, ...]
    holes: tuple[tuple[int, ...], ...]
    code_number: int | None = None
    code_letter: str | None = None
    side: str = "airside"
    #: #1071 (owner 2026-10-20): a road by its SHAPE alone (§110 ribbon,
    #: ``road_by_proportions``) — still the LOT at a wall's foot
    #: (``airport.road_ramp.wall_terraces``, 10-03c)
    road_by_proportions: bool = False
    #: a ROAD BY DEFAULT (owner 2026-11-26T23:48Z, ``classify/lot_evidence``):
    #: groundside pavement the old lot default would have made a lot, with
    #: no lot witness.  It grades as a road and follows its ground
    #: (``model/lot_ground``); where pavement STANDS (a landing's cut, a
    #: mouth's host edge) it is still read as the plate it is
    default_road: bool = False
    #: an airside SERVICE LANE at apron level (owner RULINGS 2026-12-02b (3):
    #: the baggage-cart lane along a terminal's retaining wall): an ``apron``
    #: face in every law, labelled ``class=airside_service_road`` in the patch
    service_lane: bool = False


def face_edge_ids(face) -> set[int]:
    """THE EDGE SET OF A FACE — its outer ring's and every hole ring's edge
    ids (a face ring is a cycle of EDGE ids, never of vertices)."""
    out = {int(e) for e in face.ring}
    for h in getattr(face, "holes", ()) or ():
        out.update(int(e) for e in h)
    return out


def face_vertex_set(pm, face) -> set[int]:
    """THE VERTEX SET OF A FACE read through ``PlanarMap.ring_vertices`` —
    the only lawful reading of a ring of edge ids."""
    out = {int(v) for v in pm.ring_vertices(face.ring)}
    for h in getattr(face, "holes", ()) or ():
        out.update(int(v) for v in pm.ring_vertices(h))
    return out


def face_cycles(pm, face) -> list[list[int]]:
    """A face's outer ring and its holes, each as its vertex ids in walking
    order (``PlanarMap.ring_vertices``)."""
    return [list(pm.ring_vertices(c)) for c in (face.ring, *face.holes)]


def face_vertex_ids(ring: _t.Sequence[int],
                    holes: _t.Iterable[_t.Sequence[int]]) -> list[int]:
    """THE VERTEX SET OF A FACE — its outer ring's vertices, then each hole
    ring's, in walking order, every vertex once (lane ``rwyholes``; the
    RULINGS 2026-09-13dd chip).

    A hole vertex is the face's OWN: the map lists the face among the
    vertex's ``incident_faces`` (I5) and the sidecar's ``face_holes``
    publishes the hole as part of the face.  A law stated "for every vertex
    of a runway face" that read the OUTER ring alone (``View.rings``) left
    490 vertices on 8 of HECA's 33 runway faces — the §40 shoulder ribbons
    round their zone-strip islands — priced by no crown / transverse row
    while the census judged them at the runway's cap.  Every reader of "the
    face's vertices" — the generators' ``View.face_vertices`` and the
    verifier's ``Shape.vertex_ids`` — goes through THIS function, so the two
    instruments read one population.  Rings are OPEN (first vertex not
    repeated)."""
    seen: set[int] = set()
    out: list[int] = []
    for cycle in (ring, *holes):
        for v in cycle:
            if v not in seen:
                seen.add(v)
                out.append(v)
    return out


@_dc.dataclass(frozen=True)
class Breakline:
    """A chain of edges the solver grades ALONG (longitudinal) and the
    emitter keeps as a constrained line.  ``kind`` names the producer:
    ``runway_profile``, ``taxi_centerline``, ``road_centerline``,
    ``crown_spine``, ``drainage_spine``, ``structure_outline``."""

    id: int
    kind: str
    ref: str
    edges: tuple[int, ...]
    #: The chain's code letter (taxi centrelines; RULINGS 2026-09-04t-3:
    #: a taxiway's letter applies per STRETCH — the breakline carries its
    #: own chain's letter, never a bounding face's).
    code_letter: str | None = None

    def vertices(self, pm: "PlanarMap") -> tuple[int, ...]:
        """The vertex chain in order (I6 guarantees adjacency)."""
        out: list[int] = []
        for i, eid in enumerate(self.edges):
            e = pm.edges[eid]
            if i == 0:
                nxt = pm.edges[self.edges[1]] if len(self.edges) > 1 else None
                first = e.a if nxt is None or e.b in (nxt.a, nxt.b) else e.b
                out.append(first)
            out.append(e.b if out[-1] == e.a else e.a)
        return tuple(out)


@_dc.dataclass(frozen=True)
class ShapeJoint:
    """ONE SHAPE JOINT (owner RULINGS 2026-09-08k; ``planar/shapes.py``):
    the declared boundary between two SHAPES — the label-boundary contour
    through the faces whose vertices carry both labels (no vertex is
    split: the mesh builds the step between the two nodes), or the
    midline of a GAP the step readers price (``gap``).  ``points`` in the
    frame, ``points_ll`` as lat/lon (the line the sidecar declares),
    ``pairs`` the vertex pairs across it whose largest |Δz| is the declared
    step, ``shapes`` the two shape ids."""

    id: int
    points: tuple[XY, ...]
    points_ll: tuple[tuple[float, float], ...]
    pairs: tuple[tuple[int, int], ...]
    length_m: float
    roles: tuple[str, ...]
    shapes: tuple[int, int] = (-1, -1)
    gap: bool = False


@_dc.dataclass(frozen=True)
class RoadRamp:
    """A ROAD CROSSING from one shape to another (owner RULINGS
    2026-09-08r-2; ``planar/shapes.py::_label_roads``): it belongs to
    NEITHER shape — every vertex unlabelled, every row kept — and RAMPS
    along its length at its own row law.  ``contacts_a`` / ``contacts_b``
    are its vertices shared with the two shapes, ``length_m`` the axis
    distance between the two contact centroids; the built |Δz| over it is
    the report's ramp (``pipeline/shapes.py::joint_steps``)."""

    face: int
    ref: str
    shapes: tuple[int, int]
    contacts_a: tuple[int, ...]
    contacts_b: tuple[int, ...]
    length_m: float


@_dc.dataclass(frozen=True)
class PlanarMap:
    """The map.  Mappings are id -> record; ids are dense from 0."""

    icao: str
    vertices: _t.Mapping[int, Vertex]
    edges: _t.Mapping[int, Edge]
    faces: _t.Mapping[int, Face]
    breaklines: _t.Mapping[int, Breakline]
    #: Vertices on the edge of a tile-seam band (``law.emit.seam``; M3a,
    #: additive): the graticule line the airport crosses is cut out of
    #: the map as a band the DEM owns, and these vertices bound it.
    seam_vertices: frozenset[int] = frozenset()
    #: The tunnel structures the map's ramp / wall / deck faces belong to
    #: (M4, additive): the generator and the verifier read the record,
    #: never re-derive the corridor from rings.
    structures: tuple[Tunnel, ...] = ()
    #: The basin facilities (M4b, additive): floor + wall faces per record.
    basins: tuple[Basin, ...] = ()
    #: THE OPEN CHANNELS (spec §45; owner RULINGS 2026-09-15i, additive):
    #: the road/rail corridors under a stated crossing that keep their own
    #: floor through the field.  Derived ONCE by ``planar/channel.py``;
    #: ``constraints/channel.py`` states the rows from the record and
    #: ``verify/channel.py`` judges the emitted surface against the SAME
    #: record — neither re-derives the corridor (§45 (2)).
    channels: tuple[Channel, ...] = ()
    #: THE TRENCH OBJECTS' OWN FLOORS (#1903, owner 2026-11-06; additive):
    #: ``airport/object_floor.ObjectFloor`` records whose footprint faces
    #: (ref ``object_floor:<id>``) ``constraints/object_floor`` pins to the
    #: floor surface.
    object_floors: tuple = ()
    #: THE CUTS THE PACK'S WALLS LINE (#2356 L4, additive): every object floor
    #: and tunnel with faces read along it (``model/structures.WalledCut``;
    #: a basin carries its own); the emitted rings go onto their lines.
    walled_cuts: tuple = ()
    #: THE ROAD OVERPASSES (owner RULINGS 2026-10-30f (1) / (5), #1692,
    #: additive): every pack hard deck over a mapped road no airside
    #: pavement crosses (``planar/overpass_deck._Overpass``), read before
    #: the solve; the object stage seats each on the road beneath.
    overpasses: tuple = ()
    #: #2065 THE FREE BRIDGES (``model/free_bridge.FreeBridge``, additive):
    #: the pack stage's ``Airport.free_bridges`` that no earlier planar
    #: reader took (``planar/free_bridge.admitted``); the rebake plan
    #: publishes their decks' route ends (``pipeline/rebake_inputs``).
    free_bridges: tuple = ()
    #: #2090 THE AGP GROUPS (``model/agp_group.AgpGroup``): the pack stage's
    #: ``Airport.agp_groups``, read between the stages by
    #: ``constraints/agp_level.datum_rewrite`` and published by
    #: ``pipeline/emit_stage``.  Empty = none.
    agp_groups: tuple = ()
    #: #2065 A3: the FREE / KEPT bridge stacks the planar stage kept
    #: (``planar/free_bridge.planar_stacks``: admitted, no plated deck, a
    #: graded end) — what every stack reader after the
    #: planar stage reads beside the trench stacks
    #: (``model/deck_stack.live_stacks``); ``None`` = not refined (a map
    #: built before them: every stack of the airport stands).
    bridge_stacks: tuple | None = None
    #: THE DECK END-LINE ANCHORS (spec ``deck-end-anchors-20261103``;
    #: owner RULINGS 2026-11-03c, additive): one ``structures.DeckAnchor``
    #: per end line of every pack hard deck the airport's pavement drives
    #: across, derived ONCE beside the runway caps
    #: (``constraints/runway_chord.with_runway_chord`` →
    #: ``constraints/deck_anchor.derive``) and read back by the pins, the
    #: chord knots, the crown stand-down and the sidecar.  Empty: no pack
    #: hard deck, every row as before.
    deck_anchors: tuple = ()
    #: THE PACK DECKS (deck redesign §1, additive): one
    #: structures.DeckBridge per deck piece the airport's pavement
    #: drives across, derived ONCE on the full map (planar/deck_bridge.
    #: deck_bridges; stage 1's map reads the full map's, from_full) and
    #: read by the anchors, the deck rows and the object stage's plate —
    #: whether or not a corridor runs under it.
    decks: tuple = ()
    #: owner RULINGS 2026-11-19s (1): the rings of the GENERATED decks this
    #: map WITHHOLDS (stage 1's, ``planar/deck_airside``) -- bridge windows
    #: every trend over it reads blind (``constraints/deck_anchor.deck_holes``)
    withheld_rings: tuple = ()
    #: #2156 / #2363 THE DECKS OVER WATER (``Airport.water_decks``, whole):
    #: windows every trend is blind in, their landfalls held at the plate's
    #: top (``constraints/water_deck``)
    water_decks: tuple = ()
    #: #2099 R2 THE WING CUTS (``planar/wing_cut``; ``model/wing_cut.WingCut``):
    #: the ground beside a grouped mouth's wings, held on their feet by
    #: ``constraints/wing_cut``
    wing_cuts: tuple = ()
    #: #2128 round 4 THE GRADE-SEPARATED ROAD CROSSINGS (owner RULINGS
    #: 2026-11-17d; ``planar/grade_separation``, ``model/grade_separation.
    #: RoadCrossing``): two roads one over the other share no level (the
    #: road ramp, ``airport/road_ramp``).  Empty: every crossing joined.
    road_crossings: tuple = ()
    #: #2128 round 4 (R2 spec R4) THE SURVEYED CUT beside a kept hard deck
    #: (``planar/survey_deck_cut`` region C) as ``(exterior, holes)`` frame
    #: rings: no road-ramp seed or target inside, the road follows its floor.
    survey_cuts: tuple = ()
    #: THE FIT TARGET WHERE IT IS NOT THE DEM (RULINGS 2026-09-04t-4, M3c,
    #: additive): vertex id -> the elevation the objective pulls it to.
    #: A road-family vertex prefers the CORE's clamped, laterally-levelled
    #: road profile (``airport/road_profile.py``); every other vertex is
    #: absent here and keeps ``Vertex.dem_z``.  ``dem_z`` itself stays the
    #: DEM sample: seams, reports and readers compare against terrain.
    preferred_z: _t.Mapping[int, float] = _dc.field(default_factory=dict)
    #: §50 THE RUNWAY CAP YIELDS TO ITS PINS (owner RULINGS 2026-09-18d
    #: (3), answered 18f; spec §50.1 (3), additive): runway ref -> its
    #: ``constraints.runway_yield.RunwayCap`` — the table's cap, the
    #: runway's own pin-to-pin grade and the EFFECTIVE cap the build
    #: priced it at.  Derived ONCE inside
    #: ``constraints/runway_chord.with_runway_chord`` (the one site that
    #: already holds the pins, the chords and the crossings) and read back
    #: through ``constraints.precedence.cap_of`` — the same "derived from
    #: the pins, carried by the map" channel as ``preferred_z``.  Typed
    #: ``Any`` because ``model`` may not import ``constraints``; empty on
    #: a map nothing derived over, which reads exactly as before.
    runway_caps: _t.Mapping[str, _t.Any] = _dc.field(default_factory=dict)
    #: §50 TAXIWAYS YIELD WITH THEIR RUNWAY (owner RULINGS 2026-09-30ah
    #: (1), issue #135, additive): TAXI-FAMILY face id -> its
    #: ``constraints.runway_yield.TaxiYield`` — the yielded longitudinal
    #: cap the face is priced at and the runway that yielded it.  Derived
    #: ONCE beside ``runway_caps`` (``with_runway_chord``) and read back
    #: through ``constraints.precedence.taxi_cap_for`` (``face_cap``,
    #: ``stretches``).  Empty where no runway yielded: reads as before.
    taxi_caps: _t.Mapping[int, _t.Any] = _dc.field(default_factory=dict)
    #: THE TAXI ROUTE EXCEPTION (owner RULINGS 2026-11-05a, issue #1893,
    #: additive): the ``constraints.taxi_route_yield.TaxiRoute`` records —
    #: each a route between two fixed levels its letter cap cannot join,
    #: the stretch edges it runs over and the smallest uniform cap that
    #: fits (at most ``taxi.longitudinal_exception_max``).  Derived ONCE
    #: beside ``taxi_caps`` (``with_runway_chord``) and read back through
    #: ``constraints.stretches`` (the stretch's ``cap_l``).  Empty where
    #: every route fits its letter: reads as before.
    taxi_routes: tuple = ()
    #: THE FRONTING SET (flat-pad spec v2 §5, RULINGS 2026-09-30y (3) /
    #: 30as): the vertices of every face that carries a held block's relief
    #: — the apron bodies welded to it, the junction / taxi faces touching
    #: them, and every face on the least-budget path from each held contact
    #: to its nearest fixed vertex (``constraints/no_step.hold_interval``).
    #: ``solve.design.assemble`` promotes the airside pair caps
    #: (``[design] fronting_hard_rulings``) whose every foot is in it to
    #: HARD — the one filter.  Empty: no promotion (every airport with no
    #: held block, and pass 1a).
    fronting_vertices: frozenset = frozenset()
    #: RULINGS 2026-09-30bb F2: pass 1a's values over the fronting set —
    #: a fronting cap is promoted only where pass 1a already holds it
    fronting_ref: _t.Mapping[int, float] = _dc.field(default_factory=dict)
    #: THE TAXI CHAIN'S TARGET PROFILE (owner RULINGS 2026-09-10v (1);
    #: spec §8.6, ``constraints/taxi_trend.py``): vertex id -> the ground's
    #: LONG-WAVE TREND along that vertex's taxi centreline chain, shifted
    #: linearly through the chain's runway contacts.  A channel of its OWN,
    #: never ``preferred_z``: this target is priced WEAK
    #: (``[design] taxi_trend``, below ``body_datum``) while ``preferred_z``
    #: carries the runway's ``chord`` and the core's ``road`` profile.  A
    #: runway-contact vertex is absent (the runway owns its value).
    taxi_trend_z: _t.Mapping[int, float] = _dc.field(default_factory=dict)
    #: THE TAXIWAY EDGE'S FOOT ON ITS OWN CENTRELINE (owner RULINGS
    #: 2026-10-09e; spec §61 (1), ``constraints/taxi_trend.taxi_xsec_feet``):
    #: off-centreline taxi-family vertex -> ``(a, b, t)``, the chain segment
    #: its perpendicular's foot lies on and the parameter along it.  The
    #: solve prices ONE relational row ``z_v = (1 - t)·z_a + t·z_b`` at
    #: ``[design] taxi_xsec``: the edge takes its centreline's SOLVED level.
    #: An end that is a chain's RUNWAY CONTACT is ``("pin", value)`` — the
    #: runway's value, a constant, never a column (the edge follows the
    #: runway, it does not pull it).  NOT a value and never merged into
    #: ``taxi_trend_z``: nothing may read it as "a taxi authority holds this
    #: vertex" (§61 (7) row 11).
    taxi_xsec: _t.Mapping[int, tuple[_t.Any, _t.Any, float]] = _dc.field(
        default_factory=dict)
    #: THE APRON BODY'S TARGET SURFACE (owner RULINGS 2026-09-10ar; spec
    #: §8.7, ``constraints/apron_trend.py``): vertex id -> the ground's 2-D
    #: LONG-WAVE TREND under it — a moving quadratic SURFACE fit of the
    #: production DEM over the same window.  Published only for an apron
    #: body whose plan DIAMETER exceeds that window; such a body carries NO
    #: affine ``body_datum`` rows, and a body at or under the window keeps
    #: them and is absent here.  Its own channel, priced weak
    #: (``[design] apron_trend``), like ``taxi_trend_z``.
    apron_trend_z: _t.Mapping[int, float] = _dc.field(default_factory=dict)
    #: THE GROUNDSIDE ROAD'S RAMP TARGET (owner RULINGS 2026-09-13j item 5,
    #: ruled 13aj; spec §37 (6), ``constraints/road_ramp.py``): vertex id ->
    #: ``max(DEM(s), z_contact - road_cap * s)`` along the road's own route
    #: from its airside contacts.  Its own channel, priced at the DESIGN-
    #: TARGET weight (``[design] law``) with a HARD ceiling a visual
    #: threshold above it, and it SUPERSEDES ``preferred_z`` for the
    #: vertices it governs (which are therefore absent from that mapping).
    road_ramp_z: _t.Mapping[int, float] = _dc.field(default_factory=dict)
    #: #2090 B8: vertex -> ``(AGP group id, floor)`` of a governed vertex
    #: whose ramp a datum-group stack's deck end seeds (``airport/
    #: road_ramp.with_road_ramp``); the stage-2 datum rewrite moves its
    #: target by the group's delta, never under the floor
    #: (``constraints/agp_level.datum_rewrite``)
    road_ramp_group: _t.Mapping[int, tuple[str, float]] = _dc.field(default_factory=dict)
    #: #1201 (owner RULINGS 2026-10-27t): the vertices UNDER a runway-end
    #: walled plate (``airport/walled_plate.under_plate_vertices``): hidden
    #: ground, capped under the plate's top (``constraints/walled_plate``);
    #: the plate is the step, so no pair row and no bending reaches it from
    #: the safety area (``walled_plate.release_across``, ``solve/wall_cut``)
    plate_under: frozenset = frozenset()
    #: owner RULINGS 2026-10-28p (1) (#1201): the vertices of the airport
    #: service roads AT GRADE in a runway safety area
    #: (``airport/road_profile.at_grade_rsa_vertices``): no route profile
    #: and no terrain-plane datum of their own — the safety area's level
    rsa_at_grade: frozenset = frozenset()
    #: §37 (7) THE ROAD'S ROUTE FRAME (owner RULINGS 2026-09-13av;
    #: ``airport/road_ramp.road_route_frame``): road-family ring vertex ->
    #: ``(route id, station s along that route, signed lateral t)``.  A
    #: road PAIR is priced over ``s`` — the route, never the plan chord —
    #: and a pair whose two vertices sit on DIFFERENT routes is not a pair
    #: (a switchback's two branches).  Published to the sidecar so the
    #: verify reader and the v1 census pair the same way the generator
    #: does; empty on a map the publisher never ran over (the chord law).
    road_route_frame: _t.Mapping[int, tuple[int, float, float]] = _dc.field(
        default_factory=dict)
    #: §37 (10) (2) THE ROUTES THAT ABSORBED ANOTHER (owner RULINGS
    #: 2026-09-13cs item 4): the surviving route ids of every merge, so a
    #: pair the merge NEWLY prices can be recognised where it binds a
    #: MOUTH the road ring shares with its airside neighbour — such a row
    #: is minted ONE-WAY on the road vertex (airside is king).
    road_route_merged: frozenset[int] = _dc.field(default_factory=frozenset)
    #: §37 (10) (1) THE AIRSIDE CONTACT A ROAD DOES NOT TOUCH (owner
    #: RULINGS 2026-09-13cs item 5; ``airport/road_ramp.reach_contacts``):
    #: road vertex -> ``(a, b, u, s)`` — the two vertices of the AIRSIDE
    #: edge its route END contacts within ``[road_contact] contact_reach_m``,
    #: the interpolation along that edge and the ROUTE distance from the
    #: contact.  The generator prices ONE-WAY ``z[v] <= (1-u)·z[a] +
    #: u·z[b] + cap·s``: the road ramps away from the airside's OWN SOLVED
    #: level at its own cap, and never pulls the airside (airside is king).
    road_contact_edge: _t.Mapping[int, tuple[int, int, float, float]] = \
        _dc.field(default_factory=dict)
    #: OWNER RULINGS 2026-09-27a (11): the ``road_contact_edge`` entries
    #: whose route END stands within one lane width of the airside edge —
    #: vertex -> ``(a, b, u, s)``.  Such a contact SEEDS the §37 (6) ramp
    #: from stage 1's SOLVED level of that edge (applied between §20b's
    #: stages by ``constraints/road_ramp.reach_seed_rewrite``).
    road_reach_seed: _t.Mapping[int, tuple[int, int, float, float]] = \
        _dc.field(default_factory=dict)
    #: OWNER RULINGS 2026-09-29x (Q-97 (b), issue #97): A GROUNDSIDE ROAD
    #: BETWEEN TWO AIRSIDE PAVEMENTS AT DIFFERENT LEVELS takes the LOWER
    #: pavement's level and ONE bank rises from its far kerb to the higher
    #: one.  Published pre-solve from geometry alone by
    #: ``airport/road_ramp.between_levels``; the levels are stage 1's, so it
    #: is applied between §20b's stages
    #: (``constraints/road_ramp.between_levels_rewrite``).  ``{"road": {r:
    #: (footA, footB)}, "strip": {s: (r, foot, w, d)}}`` with a foot
    #: ``(a, b, u, ref)`` on a pavement ring edge, ``w`` the strip vertex's
    #: run to the road vertex and ``d`` its run to its own foot.
    road_between_levels: _t.Mapping[str, _t.Mapping] = \
        _dc.field(default_factory=dict)
    #: OWNER RULINGS 2026-10-03b (#100, the ROAD TERRACE): a mapped-road
    #: ribbon BORDERING airside pavement takes that pavement's level (a cut
    #: terrace) and climbs at <= the road cap only on bare runs.  Published
    #: pre-solve from geometry alone by ``airport/road_ramp.road_terrace``
    #: — ``{"foot": {v: (a, b, u, ref)}, "pad": {v: ref}, "station": {v:
    #: (route, s)}}`` over every ribbon-owned vertex: ``foot`` the nearest
    #: §20b STAGE-1 pavement ring edge within its adjacent-ground reach,
    #: ``pad`` a vertex bordered only by a pad (whose level is its apron's,
    #: 10-02ag (1)); the levels are stage 1's, so the profile is applied
    #: between §20b's stages (``constraints/road_ramp.terrace_rewrite``).
    road_terrace: _t.Mapping[str, _t.Mapping] = _dc.field(default_factory=dict)
    #: §37 (9) THE COVERAGE-EDGE JOIN (owner RULINGS 2026-09-13be;
    #: ``emit/road_join.py``): road vertex -> the CORE ribbon's altitude at
    #: the first station outside the patch coverage, as an EQUALITY — the
    #: patch's road and the core's levelled road meet at one level (KCLT way
    #: 10826 station 0 stood 2.36 m over the ribbon across 7.9 m).
    road_coverage_join: _t.Mapping[int, float] = _dc.field(default_factory=dict)
    #: OWNER RULINGS 2026-09-27a (10): the §37 (9) joins whose pin the
    #: solve RELEASED because the hard set could not settle with it
    #: (``solve/pin_yield.py``) — road vertex -> ``(the ribbon's level, the
    #: level the patch took)``.  Set AFTER the solve by
    #: ``emit/road_join.with_pin_yield``, which also moves
    #: ``road_coverage_join`` to the patch's level (the ribbon yields); the
    #: sidecar publishes it as ``road_join_yield`` for the core clamp.
    road_join_yield: _t.Mapping[int, tuple[float, float]] = _dc.field(
        default_factory=dict)
    #: OWNER RULINGS 2026-10-26b, THE TILE SEAM OUTRANKS A CIFP THRESHOLD:
    #: vertex -> ``(CIFP value, built value, metres to the nearest seam pin,
    #: "runway RWY end")`` for every threshold the solve released to the
    #: seam (``constraints/threshold_seam``).  Set AFTER the solve by
    #: ``pipeline/emit_stage.with_threshold_yield``; the sidecar publishes
    #: it as ``threshold_seam_yield``.
    threshold_seam_yield: _t.Mapping[int, tuple[float, float, float, str]] = _dc.field(
        default_factory=dict)
    #: THE SHAPES (owner RULINGS 2026-09-08k, ``planar/shapes.py``): vertex
    #: id -> shape id (``NO_SHAPE`` = -1 for a vertex of no shape), face id
    #: -> shape id (a pad's majority shape), and the declared joints — the
    #: only places a step is lawful.  A generator's row whose vertices carry
    #: two shape ids is dropped at assembly (``pipeline/shapes.py``).
    shape_of_vertex: _t.Mapping[int, int] = _dc.field(default_factory=dict)
    shape_of_face: _t.Mapping[int, int] = _dc.field(default_factory=dict)
    shape_joints: tuple[ShapeJoint, ...] = ()
    #: AN APRON FACE NEVER CARRIES A TERRACE (owner RULINGS 2026-10-02v
    #: (2); issues #189 / #253): the APRON BODY faces, inside which a step
    #: is no terrace, and the AIRSIDE PAVEMENT faces (§20b stage 1's
    #: roles), the sides that do not VETO such a pair.  A vertex pair whose
    #: common faces include an apron face and are all airside reads as ONE
    #: shape (``planar.shapes.straddles``): no row is withdrawn, the pair
    #: cap stays published and no ``terrace_joints`` record is written.  A
    #: pair with a GROUNDSIDE side (a lot, groundside pavement, a service
    #: road, a terrain face) or a RIGID pad side (28b) keeps all three —
    #: terraces stay lawful groundside, which is what #253 lost when round
    #: one welded the LABELS instead (one union took KCLT's five joints).
    #: ... and the ROAD SEPARATOR (owner RULINGS 2026-09-08r-2): the
    #: vertices on a road face.  A pair touching one is never inside the
    #: apron body — the step is the ROAD's, declared at the road's edge.
    no_terrace_faces: frozenset[int] = frozenset()
    airside_pavement_faces: frozenset[int] = frozenset()
    road_separator_vertices: frozenset[int] = frozenset()
    #: The roads crossing from one shape to another (owner RULINGS
    #: 2026-09-08r-2): unlabelled, ramping, never a joint.
    road_ramps: tuple[RoadRamp, ...] = ()
    #: THE TERRAIN EDGE (owner RULINGS 2026-09-10b/10c; spec §19,
    #: additive): the edge SEGMENTS the adjacent-ground clip made, as
    #: frame polylines — the boundary beyond which there is no patch and
    #: NO BANK (the DEM's own slope is the bank) — and the rule that ended
    #: each region, by region ref (``crest`` / ``road``).
    terrain_edges: tuple[tuple[tuple[float, float], ...], ...] = ()
    edge_kind_of_ref: _t.Mapping[str, str] = _dc.field(default_factory=dict)
    #: THE RUNWAY of each runway adjacent-ground region, by region ref
    #: (``planar/zones.ZoneRegion.runway_ref``): the zone law joins a zone
    #: vertex to ITS runway's edges.  Empty on a map pickled before it —
    #: the join then falls back to the code-number class.
    zone_runway_of_ref: _t.Mapping[str, str] = _dc.field(default_factory=dict)
    #: OWNER RULINGS 2026-10-20c (39): each mapped carriageway's cut out of a
    #: band's zone 2 (``model/road_yield.RoadYield``) — its ribbon vertices
    #: are band kerb.  Empty on a map pickled before it.
    road_yield: tuple = ()
    #: ... and every carriageway cut from a band, through zone 2 or beside
    #: it (#944), as its footprint by its lanes — ``(exterior, holes)``
    #: frame rings (``planar/road_yield.road_cut_outlines``): the road's
    #: edge the band's wall stands off (``pipeline/band_road_wall``).
    road_cut_outlines: tuple = ()
    #: ... and that edge's GROUND where no patch face stands, ``(x, y, z)``
    #: (``planar/road_yield.road_cut_ground``): the road the core mesh draws.
    road_cut_ground: tuple = ()
    #: THE INSTRUMENT STATUS of each runway, by runway id (#811;
    #: ``law.reference_code.status_by_ref``): the readers of a runway FACE's
    #: zone reach (``tables.zone_edge_offset_m``) key it by the face's ref
    #: through ``reference_code.ref_status``.  Empty on a map pickled before
    #: it — every runway then reads non-instrument.
    runway_status_of_ref: _t.Mapping[str, int] = _dc.field(default_factory=dict)
    #: §37 (11) (2) THE QUAY (owner RULINGS 2026-09-15f item 2): the refs
    #: of the adjacent-ground regions that REACH the coastline.  Their
    #: land is narrower than lip + half-width by construction, so it is
    #: one plane at the pavement edge's level (``constraints/zones``
    #: prices their band at exactly zero) ending in a SEA WALL.
    quay_refs: frozenset = frozenset()
    #: §37 (11) (7) THE NATURAL SHORE (owner RULINGS 2026-09-27a (7)): the
    #: refs of the adjacent-ground regions that reach an UNDECLARED
    #: coastline wider than the lip.  They slope to the water line: the
    #: band falls at up to the bank slope (``constraints/zones``) and the
    #: coastline vertices take the water level (``constraints/water``).
    natural_shore_refs: frozenset = frozenset()
    #: ... and the WEDGES inside them where the band falls at the bank slope
    #: (frame exterior rings; ``planar/zones.ZoneRegion.shore_wedge``).
    natural_shore_wedges: tuple = ()
    #: §37 (11) THE SHORE DECISION (owner RULINGS 2026-09-29a;
    #: ``planar/shore.shore_verdict``): one record per zone region that
    #: reaches the coastline — ``(ref, kind, witness, height_m, x, y,
    #: contact_m, stations, built, gentle)`` in the frame.  ``witness ==
    #: "default"`` is a ``shore_undeclared`` row.
    shore_verdicts: tuple = ()
    #: THE PAD TERRACES (owner RULINGS 2026-09-28a (6) / 28b, issue #11;
    #: ``planar/pad_terrace``, the ONE derivation): pad ref -> the refs of
    #: the aprons / lower pads split from it by a declared terrace.  Read by
    #: ``constraints/pad_fronting.facing`` so a pad never faces back the
    #: apron it was separated from; empty on a map nothing split.
    pad_terraces: _t.Mapping[str, frozenset] = _dc.field(default_factory=dict)
    #: THE ROADS ADMITTED FOR A PAD (issue #609; owner RULINGS 2026-10-13a
    #: (1), 13d): the refs of the mapped-road ribbon cells the mint's
    #: SECOND pass made (``classify/ribbon_mint``, evidence ``pad_road``) —
    #: in the patch only because a building pad is.  Such a road serves
    #: the pad and is JUNIOR to every pavement it meets: a follower of the
    #: LAST STAGE (:func:`pad_road_faces`), solved against the levels of
    #: the map without it.
    pad_roads: frozenset[str] = _dc.field(default_factory=frozenset)
    #: THE FRONTAGE ROADS (issue #2057, ``classify/frontage_road``): the
    #: pad roads (:attr:`pad_roads`) that run ALONG a pad's frontage, and
    #: the kerbside between — they fall from the pad's rim no faster than
    #: the road's cross-section (``constraints/pad_ramp``); the ramp is
    #: along the road beyond the frontage
    frontage_roads: frozenset[str] = _dc.field(default_factory=frozenset)
    #: THE HELD TERRACES BELOW THE AIRSIDE (issue #2188,
    #: ``classify/pad_sunk``): pad ref -> its own ground (the median DEM
    #: over its area), the level ``constraints/pad_sunk_level`` holds it at
    sunk_pads: _t.Mapping[str, float] = _dc.field(default_factory=dict)
    #: THE RAMP-FOOT RUN-OUTS (issue #669; owner RULINGS 2026-10-14c (5);
    #: ``classify/ramp_runout``): run-out ref -> ``(x0, y0, dx, dy, z0)`` —
    #: where the strip leaves the graded ground at an object ramp's foot,
    #: its direction of travel and the ground's level there.  Each is also
    #: a pad road (:attr:`pad_roads`); its rows are
    #: ``constraints/ramp_runout``'s.
    ramp_runouts: _t.Mapping[str, tuple] = _dc.field(default_factory=dict)
    #: THE PAD ROADS RELEASED ABOVE THE ROAD CAP (owner RULINGS 2026-10-13e:
    #: "allow the road to steepen so we don't have a step"): face id ->
    #: ``(pad ref, run m, the grade the stretch needs)`` for every face of
    #: a pad|road network no cap-grade ramp fits on, written by the last
    #: stage (``constraints/pad_road_reach.pad_grade_release``).  The
    #: census reads it as a LIFTED longitudinal cap
    #: (``pipeline/publication.lifted_caps``); empty where every road fits.
    pad_road_released: _t.Mapping[int, tuple] = _dc.field(default_factory=dict)
    #: OWNER RULINGS 2026-10-22h (#1254): face id -> the steepest grade a
    #: PUBLIC road's own target runs at, for every public-road face whose
    #: target is over the road cap — derived once by
    #: ``airport/road_ramp.with_road_ramp`` (``airport/public_road``); read
    #: by ``constraints/public_road_release`` (the rows yield) and
    #: ``pipeline/publication.lifted_caps`` (the census lift)
    public_road_lifted: _t.Mapping[int, float] = _dc.field(default_factory=dict)
    #: OWNER RULINGS 2026-11-17 (#2122): face id -> the cap a road ON STEEP
    #: GROUND takes (``tables.road_terrain_cap``), for every non-public
    #: mapped-road face whose target runs over the road cap somewhere (``airport/public_road.
    #: steep_road_lifts``); read by ``constraints/public_road_release.
    #: steep_release`` (the rows rise to it), ``constraints/road_ramp.
    #: terrace_rewrite`` (its routes' runs) and ``pipeline/publication.
    #: lifted_caps`` (the census lift)
    steep_road_lifted: _t.Mapping[int, float] = _dc.field(default_factory=dict)
    #: #2073 (owner 2026-11-13T22:48Z, #1939 site 3): face id -> its SPAN
    #: vertices, for every groundside road / lot face a deckless mapped
    #: bridge carries (``airport/bridge_span``); read by ``constraints/
    #: bridge_span_release`` (the span's rows yield to its ground) and
    #: ``pipeline/publication.lifted_caps`` (the census lift)
    bridge_span: _t.Mapping[int, frozenset] = _dc.field(default_factory=dict)
    #: OWNER RULINGS 2026-10-27f / 27s (Q186 / Q197): vertex -> the ref of
    #: the PUBLIC road it stands on, for every vertex of a SIZED junction
    #: joint (the side street's mouth and transition, the main road's kerb
    #: it pairs with; ``airport/road_joint.junction_joints``).  Published as
    #: the sixth field of each ``road_route_frame`` record, so every reader
    #: of ``constraints/roads.road_pair_reading`` prices the same pairs of
    #: two different roads as the street's longitudinal grade; any other
    #: pair of two routes keeps the one-carriageway cross-section
    road_junction_road: _t.Mapping[int, str] = _dc.field(default_factory=dict)
    #: THE TILE-SEAM BANDS (§38 (3); owner RULINGS 2026-09-13ah/13am), as
    #: frame polygon rings — the SINGLE derivation is
    #: ``planar/overlay.seam_bands``, recorded here so every downstream
    #: reader takes THAT band and never re-derives the graticule.  The band
    #: is DRAPED DEM: no face lives in it (``dropped_seam_faces``), its
    #: edge vertices are ``seam_vertices``, and ``emit/bank.py`` derives no
    #: bank inside it and unions it into the coverage before the collar.
    seam_band_rings: tuple[tuple[tuple[float, float], ...], ...] = ()
    #: THE WALLED MOUTH EDGES (owner RULINGS 2026-10-15a (1)/(2), #714): the
    #: covered-ground deck's edge where a pack portal's walls bound it, as
    #: ``(strip ring, wall depth m, resource)`` — derived ONCE in
    #: ``planar/covered_ground``; ``airport/road_ramp`` reads each as a wall
    #: that retains its height (the road past the mouth at its own floor).
    mouth_walls: tuple[tuple[tuple[tuple[float, float], ...], float, str], ...] = ()
    #: THE MOUTHS A PORTAL IN A CUT WALLS (#2120 R2): ``(bore way ids,
    #: (x, y) on the walled edge, portal object id)`` -- derived with
    #: ``mouth_walls`` (``planar/covered_ground``); published as claimed
    #: mouths (``pipeline/publication.cut_portal_mouths``).
    portal_mouths: tuple[tuple[tuple[int, ...], tuple[float, float], str], ...] = ()
    #: THE JETWAY GROUND (issue #802; owner RULINGS 2026-10-16b (1)): the
    #: exterior rings of the PAVEMENT a terminal pad took in when it grew
    #: over its jetways — derived ONCE in ``classify/evidence._with_jetways``.
    #: ``constraints/pad_relief`` keeps it pavement-senior: a foot standing
    #: on it founds no relief target, a pad vertex on it takes none.
    jetway_ground: tuple[tuple[tuple[float, float], ...], ...] = ()
    #: THE STOREY SHELLS (#2062, RULINGS 2026-11-13w; ``model.storey_shell``):
    #: the split-level buildings laid on storey pads (``planar/storey_pad``),
    #: published as sidecar ``storey_shells`` and seated whole by the
    #: object stage
    storey_shells: tuple = ()
    #: THE PLANAR STAGE'S REGISTRIES (stage-cache spec §10 step 2, #841):
    #: the held platforms, plateaus, landings, run-outs, platform verdicts,
    #: declared terraces and the pad/airside publication this map's
    #: arrangement minted (``model.registries``).  The record is SHARED by
    #: every ``dataclasses.replace`` of the map (the constraint generators
    #: write the hold's report into ``held``) and outside equality.
    registries: Registries = _dc.field(default_factory=Registries,
                                       compare=False, repr=False)

    def __setstate__(self, state: dict) -> None:
        """A map PICKLED BEFORE A FIELD EXISTED reads that field's default
        (a registered capture or ``--solved-out`` frame outlives the tree
        that wrote it; without this ``dataclasses.replace`` on such a map
        dies on the first field added since).  The names are RECORDED and
        WARNED: a default is not the stage's answer."""
        filled = []
        for f in _dc.fields(self):
            if f.name in state:
                continue
            if f.default is not _dc.MISSING:
                state[f.name] = f.default
            elif f.default_factory is not _dc.MISSING:
                state[f.name] = f.default_factory()
            else:
                continue
            filled.append(f.name)
        self.__dict__.update(state)
        # NAMED, never silent: a frame without ``taxi_xsec`` would otherwise
        # read as "zero cross-section rows" (:attr:`unpickled_defaults`)
        self.__dict__["_unpickled_defaults"] = tuple(filled)
        if filled:
            import warnings
            warnings.warn(
                f"PlanarMap {state.get('icao', '?')}: pickled before "
                f"{len(filled)} field(s) existed — read at their defaults: "
                f"{', '.join(filled)}. A channel published at capture time "
                f"is EMPTY here; re-derive the stage that publishes it "
                f"(--from classify / planar) before reading it.",
                stacklevel=2)

    @property
    def unpickled_defaults(self) -> tuple[str, ...]:
        """The fields an older pickle did not carry and this map reads at
        their defaults (empty for a map built by this tree)."""
        return tuple(self.__dict__.get("_unpickled_defaults", ()))

    def ribbon_vertices(self) -> frozenset[int]:
        """Every vertex of a mapped-road ribbon face (:func:`is_osm_ribbon_ref`)
        — the ribbon's own and the rim / kerb vertices it shares.  The
        road-cap withdrawal reads :func:`road_cap_vertices`, never this raw
        set (#100 round 4)."""
        out: set[int] = set()
        for f in self.faces.values():
            if f.role == "service_road" and is_osm_ribbon_ref(f.ref):
                for cyc in (f.ring, *f.holes):
                    out.update(self.ring_vertices(cyc))
        return frozenset(out)

    def road_cap_vertices(self, airside_roles: _t.AbstractSet[str]) -> frozenset[int]:
        """OWNER RULINGS 2026-10-02ag (2) (#100) "ROAD CAP GOVERNS": the
        vertices UNDER a mapped-road ribbon where the runway strip's
        transverse tie is WITHDRAWN (``constraints/zones.strip_transverse``,
        ``constraints/strips._end_foot_rows``) and the road climbs at <= the
        road cap, no hill cut; published as sidecar ``road_cap_governs`` so
        the verify and the census read the same set
        (``verify/strips.runway_edge_tie``).

        THE SET IS THE ROAD'S FOOTPRINT, NEVER A PAVEMENT RIM (round 4, lane
        roadmint100e; owner 30z (1) airside is king): a ribbon vertex that
        also lies on an AIRSIDE-PAVEMENT face (``airside_roles`` = §20b
        stage 1's roles — the runway and taxi families and the apron) is
        that pavement's, and its tie is the airside's law — the ribbon is
        welded to it one-way and changes nothing there.  roadmint100b
        withdrew the tie on the whole raw set, apron and taxi rim vertices
        included."""
        air: set[int] = set()
        for f in self.faces.values():
            if f.role in airside_roles:
                for cyc in (f.ring, *f.holes):
                    air.update(self.ring_vertices(cyc))
        return frozenset(v for v in self.ribbon_vertices() if v not in air)

    def band_kerb_vertices(self, airside_roles: _t.AbstractSet[str] = frozenset(),
                           cut: bool = True) -> frozenset[int]:
        """30e (4) (spec-author RULINGS 2026-09-30e, 29r): the KERB a
        mapped-road ribbon shares with an adjacent-ground band — every
        vertex touching both an OSM ribbon face (:func:`is_osm_ribbon_ref`)
        and a ``graded_strip`` face.  It is the BAND's vertex: the band's
        rows lead there, and no road generator prices it as road.

        NEVER A PAVEMENT-RIM VERTEX (#100 round 4, lane roadmint100e): a
        vertex also on an ``airside_roles`` face (§20b stage 1's roles) is
        that pavement's — the apron's rows lead there, not the band's — so
        the kerb reading, which withholds the pavement-ceiling twin from
        every row leaving the kerb (``constraints/ceiling``), never reaches
        the airside's own rows.

        A ROAD THROUGH ZONE 2 (owner RULINGS 2026-10-20c, 39): the band is
        cut back from it (``road_yield``), so it shares no vertex — its
        ribbon vertices standing in the cut are the kerb all the same.
        ``cut=False`` leaves them out: the road's own-ground target still
        reaches them (#2121, ``airport/road_ramp._cut_kerb_ground``) — the band holds
        them under its ceiling only, so the road follows its ground below
        the band's grade instead of hanging on the objective alone."""
        rib: set[int] = set()
        band: set[int] = set()
        air: set[int] = set()
        for f in self.faces.values():
            if f.role == "graded_strip":
                tgt = band
            elif f.role == "service_road" and is_osm_ribbon_ref(f.ref):
                tgt = rib
            elif f.role in airside_roles:
                tgt = air
            else:
                continue
            for cyc in (f.ring, *f.holes):
                tgt.update(self.ring_vertices(cyc))
        # 39 (owner RULINGS 2026-10-20c): a ribbon vertex in a road's cut
        # out of zone 2 is the band's kerb too, across the stand-off, and so
        # is the zone-1 lip's where the road crosses it (``road_yield``)
        cut_kerb = ({v for y in (getattr(self, "road_yield", ()) or ()) for v in y.kerb}
                    if cut else set())
        return frozenset(((rib & band) | cut_kerb) - air)

    def roles_at(self, v: int) -> tuple[str, ...]:
        """THE VERTEX-OWNERSHIP VIEW (RULINGS 2026-09-04q-3): the roles of
        every face touching vertex ``v`` (I5 — the record, never a
        re-derivation); which of them OWNS the value is the law's question
        (``law.tables.senior_role`` / ``tier_of_roles``)."""
        return tuple(self.faces[f].role for f in self.vertices[v].incident_faces)

    def edges_of_vertex(self) -> dict[int, tuple[int, ...]]:
        """Vertex id -> incident edge ids (derived, not stored)."""
        acc: dict[int, list[int]] = {v: [] for v in self.vertices}
        for e in self.edges.values():
            acc[e.a].append(e.id)
            acc[e.b].append(e.id)
        return {k: tuple(v) for k, v in acc.items()}

    def faces_of_edge(self, eid: int) -> tuple[int, ...]:
        """The one or two faces an edge separates."""
        e = self.edges[eid]
        return tuple(f for f in (e.left_face, e.right_face) if f is not None)

    def ring_vertices(self, cycle: _t.Sequence[int]) -> tuple[int, ...]:
        """The vertex ids of an edge cycle in walking order (first not
        repeated) — I4 guarantees consecutive edges share a vertex."""
        if not cycle:
            return ()
        if len(cycle) == 1:
            e = self.edges[cycle[0]]
            return (e.a, e.b)
        e0, e1 = self.edges[cycle[0]], self.edges[cycle[1]]
        cur = e0.a if e0.b in (e1.a, e1.b) else e0.b
        out = [cur]
        for eid in cycle:
            e = self.edges[eid]
            cur = e.b if cur == e.a else e.a
            out.append(cur)
        if out[-1] == out[0]:
            out.pop()
        return tuple(out)


def vertex_tier(pm: PlanarMap, v: int, tier_of: _t.Mapping[str, int],
                lowest: int) -> int:
    """The tier a VERTEX belongs to: the most SENIOR (smallest) tier of any
    face touching it, ``lowest`` where no face does — a shared vertex is
    owned by its senior surface (``law.tables.tier_of_roles`` over
    :meth:`PlanarMap.roles_at`)."""
    best = lowest
    for r in pm.roles_at(v):
        k = tier_of[r]
        if k < best:
            best = k
    return best


class PlanarError(ValueError):
    """An invariant I1..I7 is broken; the message names the offender."""


def validate(pm: PlanarMap) -> None:
    """Check I1..I7; raise :class:`PlanarError` on the first breach.
    The producer calls this once at build; the solver and the emitters
    trust the map afterwards."""
    keys: dict[Key, int] = {}
    for vid, v in pm.vertices.items():
        if v.id != vid:
            raise PlanarError(f"I1 vertex {vid}: id mismatch {v.id}")
        if v.key in keys:
            raise PlanarError(f"I1 vertices {keys[v.key]} and {vid} share "
                              f"key {v.key}")
        keys[v.key] = vid
        if v.dem_z is None:
            raise PlanarError(f"I7 vertex {vid}: no DEM sample")
    pairs: dict[tuple[int, int], int] = {}
    for eid, e in pm.edges.items():
        if e.id != eid:
            raise PlanarError(f"I2 edge {eid}: id mismatch {e.id}")
        if e.a == e.b:
            raise PlanarError(f"I2 edge {eid}: self-loop at {e.a}")
        if e.a not in pm.vertices or e.b not in pm.vertices:
            raise PlanarError(f"I2 edge {eid}: unknown vertex")
        if e.length_key in pairs:
            raise PlanarError(f"I2 edges {pairs[e.length_key]} and {eid} "
                              f"join the same pair {e.length_key}")
        pairs[e.length_key] = eid
        if e.left_face is None and e.right_face is None:
            raise PlanarError(f"I3 edge {eid}: no face on either side")
        if e.left_face == e.right_face:
            raise PlanarError(f"I3 edge {eid}: same face both sides")
        for f in (e.left_face, e.right_face):
            if f is not None and f not in pm.faces:
                raise PlanarError(f"I3 edge {eid}: unknown face {f}")
    face_vertices: dict[int, set[int]] = {}
    for fid, f in pm.faces.items():
        if f.id != fid:
            raise PlanarError(f"I4 face {fid}: id mismatch {f.id}")
        for cycle in (f.ring, *f.holes):
            _check_cycle(pm, fid, cycle)
            for eid in cycle:
                e = pm.edges[eid]
                face_vertices.setdefault(fid, set()).update((e.a, e.b))
    incident: dict[int, set[int]] = {v: set() for v in pm.vertices}
    for fid, vs in face_vertices.items():
        for v in vs:
            incident[v].add(fid)
    for vid, v in pm.vertices.items():
        if set(v.incident_faces) != incident[vid]:
            raise PlanarError(f"I5 vertex {vid}: incident_faces "
                              f"{sorted(v.incident_faces)} != faces of its "
                              f"edges {sorted(incident[vid])}")
    for bid, b in pm.breaklines.items():
        if b.id != bid:
            raise PlanarError(f"I6 breakline {bid}: id mismatch")
        if not b.edges:
            raise PlanarError(f"I6 breakline {bid}: empty")
        for e1, e2 in zip(b.edges, b.edges[1:]):
            if e1 not in pm.edges or e2 not in pm.edges:
                raise PlanarError(f"I6 breakline {bid}: unknown edge")
            a, c = pm.edges[e1], pm.edges[e2]
            if not {a.a, a.b} & {c.a, c.b}:
                raise PlanarError(f"I6 breakline {bid}: edges {e1},{e2} "
                                  "do not share a vertex")
        if b.edges[0] not in pm.edges:
            raise PlanarError(f"I6 breakline {bid}: unknown edge")


def _check_cycle(pm: PlanarMap, fid: int, cycle: tuple[int, ...]) -> None:
    """I4: ``cycle`` is a closed walk of edges each bounding face ``fid``."""
    if len(cycle) < 3:
        raise PlanarError(f"I4 face {fid}: cycle shorter than 3 edges")
    prev_end: int | None = None
    first_start: int | None = None
    for i, eid in enumerate(cycle):
        if eid not in pm.edges:
            raise PlanarError(f"I4 face {fid}: unknown edge {eid}")
        e = pm.edges[eid]
        if fid not in (e.left_face, e.right_face):
            raise PlanarError(f"I4 face {fid}: edge {eid} does not bound it")
        if prev_end is None:
            nxt = pm.edges[cycle[(i + 1) % len(cycle)]]
            start = e.a if e.b in (nxt.a, nxt.b) else e.b
            first_start = start
            prev_end = e.b if start == e.a else e.a
            continue
        if prev_end == e.a:
            prev_end = e.b
        elif prev_end == e.b:
            prev_end = e.a
        else:
            raise PlanarError(f"I4 face {fid}: edge {eid} does not continue "
                              f"from vertex {prev_end}")
    if prev_end != first_start:
        raise PlanarError(f"I4 face {fid}: cycle does not close")


#: 30e (6): the FEED prefix a mapped-road ribbon's ref carries
#: (``small_roads:-3``) — ``classify/roles.mint_osm_ribbons`` spells refs
#: with it; the ONE reading every layer asks through
#: :func:`is_osm_ribbon_ref`.
OSM_RIBBON_FEEDS = {"airport_small_roads": "small_roads", "big_roads": "big_roads"}


def is_osm_ribbon_ref(ref) -> bool:
    """A face ref the widened road-face mint spelled (30e (6))."""
    return str(ref or "").split(":", 1)[0] in OSM_RIBBON_FEEDS.values()


#: owner RULINGS 2026-10-22g (#1246): the evidence key of a ribbon cell
#: minted OUTSIDE the airside bands' envelope, in the aerodrome's road reach
#: (``classify/ribbon_mint.road_extent``).  Such a ribbon never leads a
#: structure: :func:`is_road_reach` cells are set aside like a late gap
#: piece and cut by the finished footprints (``planar/structure_approach.
#: standing_cover``).
ROAD_REACH_KEY = "road_reach"


#: The classification roles whose faces ARE patch ROAD ribbons — the road
#: cross-section family and the groundside pavement a kerb road runs over
#: (``classify/roles.py``).  One home (#1214 round 3): the Law C mouth
#: test (``airport/wall_corridor_probe``), §34 (9)'s ramp pinch
#: (``planar/wall_corridor_ramps``) and a road overpass's end line
#: (``airport/bridge_approach``) read this set.
ROAD_ROLES = ("service_road", "service_junction", "groundside_pavement")


def is_road_reach(cell) -> bool:
    """A ribbon cell of the aerodrome's road reach (:data:`ROAD_REACH_KEY`)."""
    return bool((getattr(cell, "evidence", None) or {}).get(ROAD_REACH_KEY))


#: §52 (owner RULINGS 2026-10-04d (3), issue #334): the refs
#: ``classify/facade_mint`` spells — ``facstrip:<host pad ref>:<k>`` for the
#: graded strip under a facade wall's attached vehicles / canopy, and
#: ``faclot:<k>`` for an open-lot facade's ground.
FACADE_STRIP_PREFIX = "facstrip"
FACADE_LOT_PREFIX = "faclot"


def is_facade_strip_ref(ref) -> bool:
    """A §52 facade STRIP face (it stands at its host pad's level)."""
    return str(ref or "").split(":", 1)[0] == FACADE_STRIP_PREFIX


#: #2054: the ref ``classify/edge_line_mint`` spells — ``edgestrip:<k>:<host
#: ref>`` for the ground a pack line facade marks as its paved host's edge
#: (the host ref is everything after the second colon: a ribbon's own ref
#: carries colons and ``#``)
EDGE_STRIP_PREFIX = "edgestrip"

#: spec 2068 A2 F2: the ref ``classify/fence_yard`` spells —
#: ``fenceyard:<k>:<pad ref>`` for the ground a unit's fence encloses beside
#: its upper pad, on the fence-foot plane
FENCE_YARD_PREFIX = "fenceyard"


def is_facade_ref(ref) -> bool:
    """A face a facade mint made — a §52 strip or lot, a #2054 edge strip
    (a pack LINE facade's) or a fence yard (spec 2068 A2)."""
    return str(ref or "").split(":", 1)[0] in (FACADE_STRIP_PREFIX, FACADE_LOT_PREFIX,
                                               EDGE_STRIP_PREFIX, FENCE_YARD_PREFIX)


#: owner RULINGS 2026-11-16p (#2114): the ref ``classify/car_lot`` spells —
#: ``carlot:<k>`` for the ground under a group of parked cars
CAR_LOT_PREFIX = "carlot"


def is_car_lot_ref(ref) -> bool:
    """A #2114 CAR LOT (``classify/car_lot``): a LAST-STAGE cell, absent from
    the base map and solved alone against it (``pipeline/car_lot_stage``)."""
    return str(ref or "").split(":", 1)[0] == CAR_LOT_PREFIX


def fence_yard_pad(ref) -> "str | None":
    """The upper pad a fence yard (spec 2068 A2) is read beside, else ``None``."""
    parts = str(ref or "").split(":", 2)
    return parts[2] if len(parts) == 3 and parts[0] == FENCE_YARD_PREFIX else None


def is_edge_strip_ref(ref) -> bool:
    """A #2054 edge strip (it stands at its paved host's level)."""
    return str(ref or "").split(":", 1)[0] == EDGE_STRIP_PREFIX


def edge_strip_host(ref) -> "str | None":
    """The paved host ref an edge strip takes its level from, else ``None``."""
    parts = str(ref or "").split(":", 2)
    return parts[2] if len(parts) == 3 and parts[0] == EDGE_STRIP_PREFIX else None


def facade_strip_host(ref) -> "str | None":
    """The pad ref a facade strip is welded to, else ``None``."""
    parts = str(ref or "").split("#", 1)[0].split(":")
    return parts[1] if len(parts) >= 3 and parts[0] == FACADE_STRIP_PREFIX else None


#: §53 (owner RULINGS 2026-10-04o (a)): the ref ``classify/gap_mint`` spells
#: — ``gap:<k>``, one remainder of a pack pavement page after every pavement
#: the engine already knows.
GAP_PREFIX = "gap"


def is_gap_ref(ref) -> bool:
    """A §53 gap piece."""
    return str(ref or "").split(":", 1)[0] == GAP_PREFIX


#: §59 (owner RULINGS 2026-10-08c (6), 08g): the ref of a gap piece the §27 /
#: §37 (2) judgement classed APRON — ``gapapron:<j>``, a STAGE-1 ``apron``
#: cell graded with the whole apron.  It is NOT a gap piece
#: (:func:`is_gap_ref`), NOT late (:func:`is_late_ref`) and bears a shape by
#: its ROLE: every reader of those three is false / unchanged on it.
GAP_APRON_PREFIX = "gapapron"


def is_gap_apron_ref(ref) -> bool:
    """A §59 gap piece classed APRON (``classify/gap_mint``)."""
    return str(ref or "").split(":", 1)[0] == GAP_APRON_PREFIX


def bears_shape(face, roles: _t.AbstractSet[str]) -> bool:
    """Is ``face`` shape-bearing pavement (``planar/shapes``): by ROLE
    (``[terrace] shape_roles``), or by KIND — a §53 gap piece or one of its
    §55 parts, whatever its role (two step parts across a knife are two
    shapes with a declared gap joint; a lot and its ramp are one)."""
    return face.role in roles or is_gap_ref(face.ref)


_GAP_PART_KINDS = {"s": "step", "lot": "lot", "ramp": "ramp"}


def gap_part_kind(ref) -> str | None:
    """THE PART of a cut gap piece this ref names (spec §55 (2) 5, (13)):
    ``"step"`` (``gap:<k>/s<j>``), ``"lot"`` (``…/lot``, ``…/lot<i>``),
    ``"ramp"`` (``…/ramp<i>``), or ``None`` for an uncut piece and for
    anything that is not a gap piece.  The LAST path segment decides — the
    spellings compose (``gap:<k>/s<j>/lot``)."""
    if not is_gap_ref(ref):
        return None
    path = str(ref).split("#", 1)[0].split("/")
    if len(path) < 2:
        return None
    return _GAP_PART_KINDS.get(path[-1].rstrip("0123456789"))


def _gap_step_part(ref) -> tuple[str, str] | None:
    """``(piece, step segment)`` of a STEP-cut part's ref (``gap:<k>/s<j>``,
    whatever follows), else ``None``."""
    path = str(ref or "").split("#", 1)[0].split("/")
    if len(path) < 2 or not is_gap_ref(path[0]):
        return None
    seg = path[1]
    return (path[0], seg) if seg[:1] == "s" and seg[1:].isdigit() else None


def gap_parts_across_knife(ref_a, ref_b) -> bool:
    """Do the two refs name parts of ONE gap piece that stand ACROSS A
    DECLARED KNIFE (spec §55 (2) 4, the knife's fourth law; §55 (14) Q-D)?
    Two parts of one piece in two different STEP parts (``gap:<k>/s<i>…`` and
    ``gap:<k>/s<j>…``, i != j) — the cut puts a knife strip of ground between
    every two of them.  A lot and its ramp (one step part, a shared
    breakline) are NOT across a knife.  ONE predicate, two readers: the
    pavement fallback's generator (``constraints/pavement_cap``) and its
    census copy (``tools/check_grade``) — a pair across a knife is a STEP,
    not a grade."""
    a, b = _gap_step_part(ref_a), _gap_step_part(ref_b)
    return a is not None and b is not None and a[0] == b[0] and a[1] != b[1]


def gap_step_part(ref) -> str | None:
    """THE STEP PART a gap face belongs to (spec §55 (15) rule 2) — the unit
    that is ONE SHAPE: ``gap:<k>/s<j>`` for a step-cut part and everything
    cut from it (its lot and its ramps share breaklines: 06d's one shape),
    ``gap:<k>`` for an uncut piece and for a lot / ramp of a piece that was
    not step-cut; ``None`` for anything that is not a gap piece."""
    if not is_gap_ref(ref):
        return None
    path = str(ref).split("#", 1)[0].split("/")
    step = _gap_step_part(ref)
    return path[0] if step is None else f"{step[0]}/{step[1]}"


def shares_gap_part(pm, ids: _t.Iterable[int]) -> bool:
    """A GAP PART IS ONE SHAPE BY KIND (spec §55 (15) rule A+C, 3): do the
    faces incident to EVERY one of ``ids`` include a gap-part face?  A pair
    inside one part is one shape whatever labels its rim carries (a welded
    rim vertex keeps the standing face's label) — no contour is cut inside a
    part and no row of it is withdrawn; two vertices across a knife share no
    face, so they straddle and the knife is declared.  ONE predicate, two
    readers (the #253 pattern of ``planar.shape_airside.inside_apron_body``):
    ``planar.shapes.straddles`` and ``shape_airside.declarable_pairs``, so
    the row withdrawal and the sidecar record can never diverge."""
    common: set[int] | None = None
    for v in ids:
        vert = pm.vertices.get(v)
        if vert is None:
            return False
        fs = set(vert.incident_faces)
        common = fs if common is None else (common & fs)
        if not common:
            return False
    return bool(common) and any(is_gap_ref(pm.faces[f].ref) for f in common)


def gap_follower_faces(pm) -> tuple[list, list]:
    """THE LAST STAGE'S FOLLOWER FACES (spec §53 (9), (18)) — ONE derivation:
    ``(gap pieces, follower ribbons)``.  A follower ribbon is a mapped-road
    ribbon (:func:`is_osm_ribbon_ref`, role ``service_road``) whose ring
    carries a VERTEX of a gap piece: a road through or along a pavement is
    that pavement (the free-road ruling).  Contact at one vertex counts —
    pass C nodes the piece's corner INTO the ribbon's ring, so a ribbon it
    only touches is re-shaped by it and cannot be standing ground
    (MEASURED at HECA: ``small_roads:-18892``, one new ring node 0.24 m off
    its base edge)."""
    gap = [f for f in pm.faces.values() if is_gap_ref(f.ref)]
    gv: set[int] = set()
    for f in gap:
        gv |= face_vertex_set(pm, f)
    ribbons = [f for f in pm.faces.values()
               if f.role == "service_road" and is_osm_ribbon_ref(f.ref)
               and not gv.isdisjoint(face_vertex_set(pm, f))] if gv else []
    return gap, ribbons


def is_lead_face(face, pad_roads: _t.AbstractSet[str], runouts: _t.AbstractSet[str]) -> bool:
    """Is ``face`` a mapped road a run-out strip rides as its LEAD
    (``geom/ramp_profile.strip_level``): a mapped-road ribbon, neither a pad road nor a
    run-out itself."""
    ref = str(face.ref)
    return (getattr(face, "role", None) in ("service_road", "service_junction")
            and is_osm_ribbon_ref(ref)
            and ref not in pad_roads and ref not in runouts)


def pad_road_faces(pm) -> list:
    """THE PAD ROADS' FACES (issue #609; owner RULINGS 2026-10-13a (1),
    13d "road ramps first"): the mapped-road ribbon faces admitted for a
    pad (``PlanarMap.pad_roads``).  Followers of the last stage like a gap
    piece — "the road yields to the pad" as an ORDER: the map without them
    is built and solved first, and they are solved against its levels."""
    refs = getattr(pm, "pad_roads", None) or frozenset()
    return [f for f in pm.faces.values()
            if f.role == "service_road" and f.ref in refs] if refs else []


def drop_edges(pm) -> frozenset[frozenset[int]]:
    """The FAR-KERB edges of the fill's declared risers (the ``kerb`` of
    every ``road_terrace['wall']`` record with ``road_edge``, owner RULINGS
    2026-10-20d / 2026-10-27i; read onto the map by ``airport/riser_wall``)
    as unordered vertex pairs — the edges no late station lies on and no gap
    piece follows.  A reader of this map's own field, so every layer that
    holds the map may ask it."""
    walls = (getattr(pm, "road_terrace", None) or {}).get("wall") or {}
    return frozenset(frozenset((int(a), int(b))) for r in walls.values()
                     if r.get("road_edge") for a, b in (r.get("kerb") or ()))


def is_late_ref(ref) -> bool:
    """A LATE cell's ref: a face that JOINS THE FINISHED MAP (pass C,
    ``planar/ribbons``) and is absent from the stage-1 map — the mapped-road
    ribbons (30aa), the §52 facade cells and the §53 gap pieces.  The
    ARRANGEMENT asks this (a #2114 car lot is one too); the road laws keep asking
    :func:`is_osm_ribbon_ref`."""
    return (is_osm_ribbon_ref(ref) or is_facade_ref(ref) or is_gap_ref(ref)
            or is_car_lot_ref(ref))
