"""THE OBJECT-STAGE PLAN — data only (RULINGS 2026-09-04i 04f-1; the
CONTACT-CLUSTER law 2026-09-06g; THE SEAT RETIRED 2026-09-12s, spec §8).

A :class:`RebakePlan` is what the tile build writes beside the patch
(``o4_v2_rebake_<ICAO>.json``) and the post-mesh object stage reads.
Every member carries its welded solid PARTS — one per genuine component
of the authored file: the plan-centroid the mesh is read under, the
part's lowest authored ``y`` (``base_y``), its plan area and box — and
the plan carries the ε-CONTACT EDGES among all parts of the pack
(``airport/contact.py``).  Anchor families (``Unit``) carry the
SUBTRAHEND (a member's rendered ``y = 0`` plane is the mesh at its
anchor + AGL).  Built by ``airport/rebake_plan.py``, consumed by the
PLACEMENT path (``airport/placement_*.py``, spec §4/§6).

THE SEAT'S RESULT TYPES ARE DELETED (2026-09-12s): ``MemberSeat``,
``UnitSeat``, ``ClusterSeat``, ``PadRequest``, ``SeatResult`` and the
``DATUM_*`` constants belonged to v1's vertex rewrite, a refuted
mechanism — deleted, not gated.  No numpy, no shapely, no I/O here.
"""
from __future__ import annotations

import dataclasses as _dc
import json
import os
import typing as _t

from .deck_piece import DeckPiece
from .frame import LL


__all__ = ["Part", "Member", "Unit", "FlatDatum", "RebakePlan",
           "PLAN_VERSION", "PLAN_FILENAME", "GRADED_SURFACE_FILENAME",
           "graded_surface_path"]

#: 2: the deck signature's end lines / profile (04k, M6b); 3: tunnel wall
#: plates (05n-4); 4: parts and contact edges, feet retired (06g); 5: the
#: flat-site datum and its region (08d); 6: the parts' FEET (09s — the
#: per-component ground reading); 7: the LINE OBJECT verdict per part and
#: its widened DRAPE STATIONS (10bb, spec §16); 8: the AUTHORED-FRAME
#: ABUTMENTS (10ay, spec §17 — cross-placement grouping inside one
#: anchor plane); 9: ``Member.elevated_deck`` (11a); 10: THE WELDED DECK's
#: ``Member.deck_shade_ring`` / ``deck_pier_ratio`` (issue #14,
#: ``welded-deck-spec.md`` §1 (4)); 16: a kept deck's JOINED ends (#2090 B6).
PLAN_VERSION = 16
#: ``<patch dir>/o4_v2_rebake_<ICAO>.json`` — beside v1's worklist.
PLAN_FILENAME = "o4_v2_rebake_{icao}.json"

#: ``<ICAO>.graded.json`` beside the patch — the emitted DESIGN SURFACE the
#: post-mesh object stage reads its §6 classes off (``placement_plan.
#: pads_rims_from_graded``).  The pipeline writes it into the engine's
#: ``tmp/`` scratch; the object stage runs at the end of ``build_mesh``,
#: with no handle on that build's ``res`` — so the tile driver's patch
#: build PLACES it beside the patch exactly as the plan is.
#: ``include_patches`` reads ``*.patch.osm`` only, so a JSON beside the
#: patch is inert to every other consumer.
GRADED_SURFACE_FILENAME = "{icao}.graded.json"


def graded_surface_path(patch_dir: str, icao: str) -> str:
    """Where the patch build puts it / the object stage looks for it."""
    return os.path.join(patch_dir, GRADED_SURFACE_FILENAME.format(icao=icao))



# ── the plan ─────────────────────────────────────────────────────────────

def _rings(raw) -> tuple:
    """§16g (7) (1)'s footprint rings from the plan.  A plan written
    before RULINGS 2026-09-14j carries ONE FLAT ring (a list of
    ``[lat, lon]`` pairs); one written after carries a LIST of rings, one
    per blob.  Both shapes are read, so an older frame is never silently
    mis-parsed into nonsense."""
    if not raw:
        return ()
    head = raw[0]
    if len(head) == 2 and not isinstance(head[0], (list, tuple)):
        return (tuple((float(a), float(b)) for a, b in raw),)
    return tuple(tuple((float(a), float(b)) for a, b in r) for r in raw if r)


@_dc.dataclass(frozen=True)
class Part:
    """One welded solid part of a member (a genuine component of the
    authored file, index ``comp`` into ``obj8.solid_components``): the
    world position of its plan centroid (the mesh is read there), its
    lowest authored ``y``, plan area and plan box ``(min_lat, min_lon,
    max_lat, max_lon)``.  ``pid`` is its index in the plan's contact
    graph.

    ``feet`` (RULINGS 2026-09-09s (2)) are the component's own GROUND
    FEET — its lowest solid vertices within ``[basin] contact_band_m`` of
    its own minimum, ``(lat, lon, authored y)``, at most
    ``[rebake] foot_samples_max`` spread over the plan.  The seat reads
    the mesh at each and takes the median of ``z − y`` as the part's seat
    target.  EMPTY means the plan judged the part ELEVATED (its
    ``base_y`` stands more than ``elevated_base_m`` above the minimum of
    its contact structure) — or that the plan predates 09s, in which case
    ``emit/clusters`` falls back to one foot at the centroid carrying
    ``base_y``, which is the pre-09s reading exactly."""

    pid: int
    comp: int
    lat: float
    lon: float
    base_y: float
    area_m2: float
    box: tuple[float, float, float, float]
    feet: tuple[tuple[float, float, float], ...] = ()
    #: THE LINE OBJECT (owner RULINGS 2026-09-10bb; ``airport/line_object``,
    #: spec §16): a component of a fence / kerb / jet-blast line / light
    #: string.  It forms NO body with what it touches and founds NO foot
    #: for one; its ``feet`` are its DRAPE STATIONS and it is seated per
    #: SEGMENT — every vertex takes the delta of the nearest station.
    line: bool = False
    #: §16g (7) (1) THE FOOTPRINT POLYGON (owner RULINGS 2026-09-14c item
    #: 1, amended 14j): this component's plan OUTLINE — the union of its
    #: projected triangles, simplified OUTWARD — as ``(lat, lon)``
    #: vertices, at most ``contact.FOOTPRINT_RING_MAX`` of them.  §16g (1)'s unit
    #: chains on THIS, never on ``box`` — a rotated building's lat/lon box
    #: overlaps a neighbour whose footprint is 20 m away, and that chain
    #: handed a rail deck's datum to 1,509 HECA bodies (14g).  EMPTY in a
    #: plan written before the field, and the reader then falls back to
    #: ``box`` and SAYS SO.
    rings: tuple[tuple[tuple[float, float], ...], ...] = ()
    #: §16g (10) (4) WHAT CHAINS (owner RULINGS 2026-09-14ah): this
    #: component's own SOLID HEIGHT — the authored ``y`` extent of its
    #: geometry, ``box_max[y] - box_min[y]`` in ONE frame (the placed box;
    #: placement is a rigid y-translation, so the placed extent IS the
    #: authored one).  Written as ``box_max[y] - base_y`` until RULINGS
    #: 2026-09-14bo, which mixed a PLACED maximum with an AUTHORED minimum
    #: and made this an MSL number.  A body whose tallest component
    #: is under ``[placement] chain_min_height_m`` is a THIN body (a floor
    #: slab, a plate, a deck, a canopy, an apron object) and is a LEAF of
    #: the cluster chain: it is seated, but it never links two walled
    #: bodies.  MEASURED at HECA: two single-component ``T3_4.obj`` plates
    #: authored 15.73 m up, extent 0.00 m, carried 1,822 and 1,772 of the
    #: T3 district's 9,333 touch edges between them.  0.0 in a plan
    #: written before the field, and the reader then SAYS SO rather than
    #: reading every body as thin.
    height_m: float = 0.0
    #: THE SCATTER PIECE (spec ``pack-read-once-fast-spec.md`` §B.2, issue
    #: #29; owner RULINGS 2026-09-18q / 18t (4)): a piece of a many-small-
    #: components resource (a bush, a palm with its fronds, a cart, a
    #: person).  No ring (§16g reads it by its BOX), ONE foot, no ε-contact
    #: across pieces or placements — it never forms a rigid body with what
    #: it touches, never states a row, never joins a cluster.  It is SET
    #: DOWN on the surface on its own, or rides the unit whose footprint it
    #: overlaps (a pack's hill object, a building — 13bo, 18t (4)).
    scatter: bool = False


def _spans_of(raw: _t.Any) -> tuple:
    """A plan's ``deck_spans`` read back (``Member.deck_spans``)."""
    if not raw:
        return ()
    a, b, spans, *rest = raw
    cap = None if not rest or rest[0] is None else float(rest[0])
    tops = tuple(float(t) for t in rest[1]) if len(rest) > 1 and rest[1] else ()
    return ((float(a[0]), float(a[1])), (float(b[0]), float(b[1])),
            tuple((float(x), float(y)) for x, y in spans),
            *(() if cap is None and not tops else (cap,)), *((tops,) if tops else ()))


@_dc.dataclass(frozen=True)
class Member:
    """One resource of a unit.  ``authored_path`` is what was read
    (``.anchor_bak`` where one exists); ``live_path`` what a bake writes.
    ``resource`` is the pack-relative path the writer keys on."""

    id: str
    resource: str
    authored_path: str
    live_path: str
    heading_deg: float
    parts: tuple[Part, ...] = ()
    deck_ring: tuple[LL, ...] | None = None
    deck_top_y: float | None = None
    deck_datum_z: float | None = None
    #: THE DECK SIGNATURE (04k; ``airport/deck_signature.py``): ``"flag"``
    #: (``ATTR_hard_deck``), ``"signature"`` (a plate spanning a bridge
    #: way / below-grade region), ``"family"`` (a member of a deck family
    #: without a plate: its parts in contact with the deck seat WITH it,
    #: 06g), else ``""``.
    deck_kind: str = ""
    #: A signature deck's abutment END LINES ``((a, b), (c, d))`` in
    #: ``(lat, lon)`` — where the seat reads the ground (R12: deck top at
    #: the abutment grade; the landward walk starts here).
    deck_ends: tuple[tuple[LL, LL], tuple[LL, LL]] | None = None
    #: §16e (2): the deck END LINES sampled at ``[bridge]
    #: abutment_sample_step_m`` — the STATIONS whose ground the deck top
    #: is the datum of, in ``(lat, lon)``, the same shape
    #: ``plate_stations`` carries.  Stamped for a FLAG deck standing over
    #: no graded face (``deck_datum_z`` None); empty for every other
    #: member, and empty in every plan written before §16e.
    deck_end_stations: tuple[LL, ...] = ()
    #: ...and its deck-top PROFILE ``(s, y)``: ``s`` metres from the
    #: start end's midpoint along the axis, ``y`` the authored top there
    #: (what the mid-span clearance test reads).
    deck_profile: tuple[tuple[float, float], ...] = ()
    #: The evidence the signature recorded (one line per fact).
    deck_evidence: tuple[str, ...] = ()
    #: The plate's STATIONS ``(lat, lon, authored y)``: near-horizontal
    #: faces of its own components spread along the axis — the clearance
    #: test's witnesses (``deck_min_clearance_under_m``).
    deck_stations: tuple[tuple[float, float, float], ...] = ()
    #: THE WALL PLATE (05n-4; ``airport/tunnel_objects``): a tunnel wall
    #: object's authored plate height and the STATIONS ``(lat, lon)`` along
    #: its wall band where the seat reads the ground — the member seats
    #: so that ``base + plate_y`` equals the ground there.  ``None`` / empty
    #: for every other member.
    plate_y: float | None = None
    plate_stations: tuple[LL, ...] = ()
    #: THE BASIN FLOOR'S CLEARANCE (owner RULINGS 2026-09-11t, spec §24 (2);
    #: ``[basin] floor_clearance_m``): the plate stands this far ABOVE the
    #: ground its stations read.  The stations of a basin member lie on the
    #: TRENCH FLOOR, which the floor row now puts ``floor_clearance_m``
    #: under the plate — without this the seat would read that lowered
    #: floor as the plate's ground and chase the object down with it, and
    #: the terrain would be coplanar with the plate again.  0.0 for a
    #: tunnel wall plate (its stations read at-grade ground) and for every
    #: plan written before 11t — the pre-11t law exactly.
    plate_clearance_m: float = 0.0
    #: owner RULINGS 2026-10-27u (#1201): ``"walled"`` — the plate is a
    #: RUNWAY-END WALLED PLATE's (``airport/walled_plate``): its datum is read
    #: at any authored height (§16e (1)'s crest plate reads ``plate_y > 0``
    #: only).  ``""`` for every other member and in every older plan.
    plate_kind: str = ""
    #: deck-end-anchors spec §3: a hard deck's zero as its end-line ANCHORS
    #: state it (``constraints/deck_anchor``) — the plate zero the object
    #: stage reads off the built surface equals it where no anchor yielded.
    #: #2090: a KEPT bridge's deck carries here the seat the pack stage
    #: predicted and graded its ends to (``rebake_plan.with_kept``; the seat
    #: where every end was graded, ``bridge_approach.approach_seat``).
    #: ``None`` for every other member and in every older plan.
    #: owner RULINGS 2026-11-18i: a pack deck cut to its SPANS
    #: (``planar/deck_span_cut``): ``(a, b, ((s_a, s_b), ...)[, cap[,
    #: tops]])`` -- the source piece's axis ends ``(lat, lon)``, each span in
    #: metres from ``a``, the grade a span may take between its end lines
    #: (18i (b)) and each plate station's deck top off their mean;
    #: the frame keeps those bands, each graded, and drops the at-grade rest
    #: (``airport/deck_plates``).  Empty for every other member
    deck_spans: tuple = ()
    #: walled-multibridge spec W9: EVERY hard-deck piece of the member
    #: (``model/deck_piece``), each tagged span or rider with its own end
    #: stations, tops and span cut; ``deck_ring`` stays the largest piece's
    #: ring for its old readers.  Empty in every plan before W9
    deck_rings: tuple[DeckPiece, ...] = ()
    anchor_zero: float | None = None
    #: #2065 S2: a FREE BRIDGE's deck (``plate_kind == "free"``,
    #: ``planar/free_bridge``): its bridge's id, the driven layer's top at
    #: each route end (``deck_ends`` are then the ROUTE end lines, not the
    #: rectangle's) and whether each end meets land (W7).  Empty for every
    #: other member and in every plan before version 14.
    free_bridge: str = ""
    deck_end_tops: tuple[float, ...] = ()
    deck_end_land: tuple[bool, ...] = ()
    #: #2065 A3 rule 9: a KEPT bridge's deck (an all-deck frame the witness
    #: holds): per RECTANGLE end (``deck_ends``), whether the terrain is
    #: graded up to it at the pack stage — the seat then leaves that end out
    #: (``bridge_approach.approach_seat(graded=)``).  Empty for every other
    #: member and in every plan before version 15.
    deck_end_graded: tuple[bool, ...] = ()
    #: THE FOUNDATION SKIRT (owner RULINGS 2026-09-10ag; spec §22.3):
    #: this member's resource carries a uniform below-zero extent across
    #: its footprint (``airport/skirt.is_skirt``).  A body EVERY one of
    #: whose members is skirted seats at its LOW-side foot instead of
    #: 10i's median, so the low side touches the ground and the high side
    #: buries into the skirt.  Absent from an older plan = ``False`` =
    #: the pre-10ag law exactly.
    skirted: bool = False
    #: THE ELEVATED DECK (owner RULINGS 2026-09-11a; spec §17.5;
    #: ``airport/deck_signature.elevated_deck``): this member's resource
    #: carries a PLATE on PIERS — a plate elevated over its own floor
    #: whose ground-contact footprint is a small fraction of it.  It is
    #: the GATE on the cross-placement abutment group: only an elevated
    #: deck may become the JUNIOR of a body in another placement (a
    #: building seats on its own feet, 10i).  Absent from an older plan
    #: = ``False`` = no cross-placement group at all.
    elevated_deck: bool = False
    #: THE SCATTER MEMBER (spec ``pack-read-once-fast-spec.md`` §B.2, issue
    #: #29): the placement of a SCATTER resource (``airport/scatter.py``'s
    #: verdict after the placement-level exemptions ``pack_partition.
    #: _build_member`` applies) — every part of it is a scatter piece.
    scatter: bool = False
    #: THE WELDED DECK (issue #14; ``welded-deck-spec.md`` §1 (4)): for a
    #: ``flag`` member whose plate stands over its unit's zero on PIERS
    #: (``airport/deck_signature.welded_deck``), its SHADE — the deck ring
    #: minus the filled section of what stands under it — as POLYGONS in
    #: ``(lat, lon)``, each ``(outer ring, *hole rings)``.  The ground under
    #: it is never a building's pad (§2).  ``None`` for every other member
    #: and in every plan written before version 10 (which then mints as
    #: before).
    deck_shade_ring: tuple[tuple[tuple[LL, ...], ...], ...] | None = None
    #: ...and the section's filled share of the deck ring that verdict was
    #: taken on (``None`` where no reading was made).
    deck_pier_ratio: float | None = None
    #: THE BASE PROFILE (``docs/specs/building-base-profile-spec.md`` §1 (4);
    #: owner RULINGS 2026-10-01f / 10-01k): this member's base read, as the
    #: JSON record ``airport/obj8_grade.profile_to_json`` mints — the
    #: verdict (``flat`` / ``stepped`` / ``sloped`` / ``feet``), the base
    #: PLANES with their authored-frame polygons, the RISERS between them
    #: and a SLOPED base's own gradient.  Derived ONCE per resource at the
    #: pack read (``obj8.ResourceCache.base_profile``) and carried here so
    #: the planar stage and ``tools/obj8_split_report --base-profile`` read
    #: the SAME record instead of re-deriving it (§6's STOP: "any
    #: ``--base-profile`` read that disagrees with the planar stage's
    #: published planes (two readers of one law)").
    #:
    #: Kept as the plain dict, not a ``BaseProfile``: this model module
    #: stays free of shapely, and ``obj8_grade`` keeps the ONE codec.
    #: Empty in every plan written before version 11 — which
    #: ``profile_from_json`` reads as FEET with no plane, i.e. §1 (3)'s
    #: "a unit with no base plane keeps today's law exactly".
    base_profile: dict = _dc.field(default_factory=dict)
    #: THE PLACEMENT ORIGIN (base-profile spec §1 (3), the COMPOSED-unit
    #: roof test): this member's own DSF ``OBJECT`` row position as
    #: ``(lat, lon)`` — the point the authored frame ``(x, z)`` is rotated
    #: about by :attr:`heading_deg` (``obj8.placement_affine``).
    #:
    #: WHY THE PLAN HAS TO CARRY IT.  §1 (3) composes the members of one
    #: §16g unit into ONE frame and RE-RUNS the roof test there, because a
    #: member's own read cannot see supports that live in a SIBLING member
    #: (the HECA T3 halls: 113 planes at the per-member upper bound, the
    #: spec's §6 STOP).  The composition needs each member's heading AND
    #: its plan translation; ``heading_deg`` was already here, this is the
    #: translation.  Nothing else in the plan carries it: ``Part.lat/lon``
    #: is a COMPONENT's plan centroid in the world, and recovering an
    #: origin from one would need the authored centroid the plan does not
    #: hold.
    #:
    #: ``None`` in a plan written before version 12, and the composition
    #: then falls back to the VERTICAL-ONLY roll-up and SAYS SO (the
    #: per-member upper bound §1 (3) names as "what a dry report reads").
    origin: "LL | None" = None
    #: THE AUTHORED ZERO (owner Q54, #1102; ``obj8.PlacedObject.zero_y``):
    #: the authored y the partition read this member's frame against — a
    #: converted ``OBJECT_MSL`` row standing above its origin.  Every
    #: ``Part.base_y`` is relative to it; the writer restores the pristine
    #: frame by it (``placement_file``), so such a member is never kept
    #: whole.  0.0 for every other member (and absent from the plan).
    zero_y: float = 0.0
    #: spec 2120-F R1 (``obj8.PlacedObject.floor_zero``): ``zero_y`` is the
    #: frame's AIRSIDE FLOOR, a storey over a lower floor (absent when not)
    floor_zero: bool = False


@_dc.dataclass(frozen=True)
class Unit:
    """One anchor family: every placement sharing one anchor spelling.
    The SUBTRAHEND of its members' deltas and the scope of a structure
    seat (06g) — no longer the seat's rigid unit."""

    id: str
    anchor: LL
    agl_m: float
    members: tuple[Member, ...]


#: A ring of ``(lat, lon)`` points.
RingLL = tuple[LL, ...]


@_dc.dataclass(frozen=True)
class FlatDatum:
    """THE FLAT-SITE DATUM AT THE SEAT (RULINGS 2026-09-08d; spec
    ``othh-seat-artefacts-spec.md``): the verdict the pipeline measured
    (``airport/flat_site.py``, 05k-2), its datum ``z0_m`` and the REGION
    the datum is priced over (pavement ∪ boundary ⊕ margin) as
    ``(outer, holes)`` rings in ``(lat, lon)``.  ``substitutes`` mirrors
    ``FlatVerdict.substitutes``: only then does the datum reach the
    anchor and the ground the seat reads."""

    verdict: str
    z0_m: float | None
    source: str
    region: tuple[tuple[RingLL, tuple[RingLL, ...]], ...] = ()

    @property
    def substitutes(self) -> bool:
        return self.z0_m is not None and self.verdict in ("flat_candidate", "flat_declared")

    def to_dict(self) -> dict[str, _t.Any]:
        return {"verdict": self.verdict, "z0_m": self.z0_m, "source": self.source,
                "region": [[[list(p) for p in outer], [[list(p) for p in h] for h in holes]]
                           for outer, holes in self.region]}

    @classmethod
    def from_dict(cls, d: _t.Mapping[str, _t.Any]) -> "FlatDatum":
        ring = lambda r: tuple((float(a), float(b)) for a, b in r)      # noqa: E731
        return cls(str(d["verdict"]), None if d.get("z0_m") is None else float(d["z0_m"]),
                   str(d.get("source", "")),
                   tuple((ring(outer), tuple(ring(h) for h in holes))
                         for outer, holes in d.get("region", ())))


@_dc.dataclass(frozen=True)
class RebakePlan:
    """What the post-mesh seat reads; JSON round-trips exactly.
    ``contacts`` are the ε-contact edges ``(pid, pid)`` over every
    member's parts (``[rebake] contact_epsilon_m``); ``flat`` the
    flat-site datum the seat honours (08d), ``None`` when the pipeline
    measured none."""

    icao: str
    pack_name: str
    pack_root: str
    units: tuple[Unit, ...]
    skipped: tuple[tuple[str, str], ...]
    counts: _t.Mapping[str, int]
    contacts: tuple[tuple[int, int], ...] = ()
    flat: FlatDatum | None = None
    #: THE AUTHORED-FRAME ABUTMENTS (owner RULINGS 2026-09-10ay; spec
    #: §17): ``(pid, pid)`` pairs of ONE anchor plane whose plan
    #: footprints overlap and whose authored z lies within ``[rebake]
    #: plate_gap_max_m``, carrying no ε-contact edge.  They bind no body
    #: — they GROUP the bodies they fall in, which take the senior
    #: body's delta.  Empty in a plan written before 10ay.
    abutments: tuple[tuple[int, int], ...] = ()
    #: AUTHORED TO THE CUT (object-placement spec §18 (3) (b); owner
    #: RULINGS 2026-10-07c (3)-(5)): one record per tunnel wall object and
    #: basin witness the planar map admitted — ``id``, ``resource``,
    #: ``datum`` (``crest`` / ``rim``), ``seat`` (``authored (cut)``: the
    #: author's seat is kept, the placement is in no unit and nothing is
    #: written for it; ``re-seated``: plate-seated as before), ``h_cut_m``
    #: (the datum over the grade with the authored seat on the cut) and,
    #: for a wall, ``h_uncut_m`` / ``proud_m`` (a re-seated crest's target
    #: over the grade).  Empty in a plan written before version 13.
    authored_seats: tuple[_t.Mapping[str, _t.Any], ...] = ()
    #: unit-platform spec §2 (owner RULINGS 2026-09-28a (2)): THE ONE
    #: CONNECTOR VERDICT, stamped at planar time on the load partition and
    #: carried here for the object stage — every §16g (6) connector as the
    #: JSON form of ``airport.footprint_connector.ConnectorVerdict`` (its
    #: pids, ends, S1/S3/S4 readings and ``solid``).  Empty in a plan
    #: written before the field; the object stage then keeps its own
    #: staged connector reading and SAYS SO.
    connectors: "tuple[_t.Mapping[str, _t.Any], ...] | None" = None
    #: THE AIRPORT'S apt.dat where the plan's pack ships none (an objects-only
    #: COMPANION, ``airport/companion``; #1639): the stands the airside floor
    #: is read at are the AIRPORT's (``airside_group_seat.stands_of``), not
    #: the pack's.  ``""`` = ``<pack_root>/Earth nav data/apt.dat``.
    apt_dat: str = ""
    #: #1726: the part ids that ε-touch a TERRAIN-ADAPTED member of their own
    #: anchor family (never re-seated, so its zero is the mesh at the
    #: origin); their connected unit takes that zero
    #: (``airport/adapted_riders.touching_adapted``).  Empty in an older plan.
    adapted_frame_pids: tuple[int, ...] = ()
    #: THE AIRPORT'S ORIGIN TILE (#1645): the tile whose DSF rows the bare
    #: ``dsf:obj<i>`` ids name; a neighbour tile's row is ``dsf:obj<i>@<tile>``
    #: (``airport/dsf.row_of``).  ``None`` in an older plan: its bare ids
    #: are the rows of whichever tile's DSF the object stage writes.
    origin_tile: tuple[int, int] | None = None
    #: THE PERIMETERS OUR GROUND IS GRADED TO (owner RULINGS 2026-11-25m
    #: (2)/(3); ``airport/unit_perimeter``): one record per seated group --
    #: its zero, its stations' intervals, its plan and its interiors' cells
    #: -- read by the tile build's raster grade (``auto_patch/
    #: terrain_cut_stage``).  Empty in an older plan: nothing is graded.
    perimeters: tuple[_t.Mapping[str, _t.Any], ...] = ()
    #: THE FOOTPRINT GROUPS (owner RULINGS 2026-12-02a; ``airport/
    #: footprint_view``): ``(pid, group id)`` for every part the load's view
    #: read, a free line's group id -1.  Stage 1: carried, read by nothing.
    #: Empty in an older plan.
    footprint_groups: tuple[tuple[int, int], ...] = ()
    #: THE GROUP SEATS (owner RULINGS 2026-12-04a/b; ``constraints/
    #: group_seat.published``): one record per seated object group --
    #: ``gid``, ``z0`` (MSL of every member's authored y = 0), ``source``,
    #: ``pids``, the pads pinned at z0 + y_k.  Empty in an older plan.
    group_seats: tuple[_t.Mapping[str, _t.Any], ...] = ()

    def bounds(self) -> tuple[float, float, float, float]:
        """``(min_lon, min_lat, max_lon, max_lat)`` over every witness."""
        lats: list[float] = []
        lons: list[float] = []
        for u in self.units:
            lats.append(u.anchor[0]); lons.append(u.anchor[1])
            for m in u.members:
                for p in m.parts:
                    lats.extend((p.box[0], p.box[2])); lons.extend((p.box[1], p.box[3]))
                for la, lo in (m.deck_ring or ()):
                    lats.append(la); lons.append(lo)
                for la, lo in m.plate_stations:
                    lats.append(la); lons.append(lo)
        if not lats:
            return (0.0, 0.0, 0.0, 0.0)
        return (min(lons), min(lats), max(lons), max(lats))

    def to_dict(self) -> dict[str, _t.Any]:
        return {
            "version": PLAN_VERSION, "icao": self.icao,
            "pack_name": self.pack_name, "pack_root": self.pack_root,
            "counts": dict(self.counts),
            "skipped": [list(s) for s in self.skipped],
            "contacts": [[a, b] for a, b in self.contacts],
            "abutments": [[a, b] for a, b in self.abutments],
            "authored_seats": [dict(r) for r in self.authored_seats],
            "connectors": (None if self.connectors is None
                           else [dict(c) for c in self.connectors]),
            "flat": None if self.flat is None else self.flat.to_dict(),
            **({"apt_dat": self.apt_dat} if self.apt_dat else {}),
            **({"adapted_frame_pids": list(self.adapted_frame_pids)}
               if self.adapted_frame_pids else {}),
            **({"origin_tile": list(self.origin_tile)}
               if self.origin_tile is not None else {}),
            **({"perimeters": [dict(r) for r in self.perimeters]}
               if self.perimeters else {}),
            **({"footprint_groups": [[p, g] for p, g in self.footprint_groups]}
               if self.footprint_groups else {}),
            **({"group_seats": [dict(r) for r in self.group_seats]}
               if self.group_seats else {}),
            "units": [{
                "id": u.id, "anchor": [u.anchor[0], u.anchor[1]], "agl_m": u.agl_m,
                "members": [{
                    "id": m.id, "resource": m.resource,
                    "authored_path": m.authored_path, "live_path": m.live_path,
                    "heading_deg": m.heading_deg,
                    "parts": [[p.pid, p.comp, p.lat, p.lon, p.base_y, p.area_m2, *p.box,
                               [list(f) for f in p.feet], p.line,
                               [[list(v) for v in r] for r in p.rings],
                               p.height_m]
                              for p in m.parts],
                    "deck_ring": None if m.deck_ring is None
                    else [[a, b] for a, b in m.deck_ring],
                    "deck_top_y": m.deck_top_y, "deck_datum_z": m.deck_datum_z,
                    "deck_kind": m.deck_kind,
                    "deck_ends": None if m.deck_ends is None
                    else [[[a, b] for a, b in e] for e in m.deck_ends],
                    "deck_profile": [[s, y] for s, y in m.deck_profile],
                    "deck_evidence": list(m.deck_evidence),
                    "deck_stations": [list(st) for st in m.deck_stations],
                    "deck_end_stations": [[a, b] for a, b in m.deck_end_stations],
                    "plate_y": m.plate_y,
                    "plate_clearance_m": m.plate_clearance_m,
                    "plate_kind": m.plate_kind,
                    "anchor_zero": m.anchor_zero,
                    **({"deck_spans": [list(m.deck_spans[0]), list(m.deck_spans[1]),
                                       [list(q) for q in m.deck_spans[2]],
                                       *[list(q) if isinstance(q, tuple) else q
                                         for q in m.deck_spans[3:5]]]}
                       if m.deck_spans else {}),
                    **({"deck_rings": [p.to_dict() for p in m.deck_rings]}
                       if m.deck_rings else {}),
                    "free_bridge": m.free_bridge,
                    "deck_end_tops": list(m.deck_end_tops),
                    "deck_end_land": list(m.deck_end_land),
                    "deck_end_graded": list(m.deck_end_graded),
                    "plate_stations": [[a, b] for a, b in m.plate_stations],
                    "skirted": m.skirted,
                    "elevated_deck": m.elevated_deck,
                    "deck_shade_ring": None if m.deck_shade_ring is None
                    else [[[list(p) for p in r] for r in poly]
                          for poly in m.deck_shade_ring],
                    "deck_pier_ratio": m.deck_pier_ratio,
                    "base_profile": dict(m.base_profile or {}),
                    "origin": (None if m.origin is None
                               else [float(m.origin[0]), float(m.origin[1])]),
                    **({"zero_y": m.zero_y} if m.zero_y else {}),
                    **({"floor_zero": True} if m.floor_zero else {}),
                } for m in u.members],
            } for u in self.units],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))

    @classmethod
    def from_dict(cls, d: _t.Mapping[str, _t.Any]) -> "RebakePlan":
        # Version 15 is version 14 plus ``Member.deck_end_graded`` (#2065 A3
        # rule 9): a 14 plan reads with no graded end — every kept deck
        # seated as today.  Purely additive; the window widens to seven
        # (``PLAN_VERSION - 6``) and this bump retires nothing.
        # Version 14 is version 13 plus ``Member.free_bridge`` /
        # ``deck_end_tops`` / ``deck_end_land`` (#2065 S2): a 13 plan reads
        # with no free bridge — every free deck on today's path.  Purely
        # additive, so the window widens to six (``PLAN_VERSION - 5``) and
        # this bump retires nothing.
        # Version 13 is version 12 plus ``authored_seats`` (object-placement
        # spec §18): a 12 plan reads with none — every admitted wall and
        # pit plate-seated, the pre-§18 law exactly.  Purely additive — and
        # the window is WIDENED to five for it (``PLAN_VERSION - 4``), so
        # this bump retires nothing: a v9 plan still loads
        # (``test_welded_deck``'s twin).  Reported, lane ``walls3``.
        # Version 12 is version 11 plus ``Member.origin`` (the placement
        # row's own ``(lat, lon)``, base-profile spec §1 (3)): an 11 plan
        # reads with ``origin`` None, and the unit composition then falls
        # back to the VERTICAL-ONLY roll-up — the per-member UPPER BOUND
        # §1 (3) names — instead of the composed roof test, and SAYS SO
        # (``composition: "vertical_only"``).  Purely additive: no field
        # the seat reads moves.
        #
        # Version 11 is version 10 plus ``Member.base_profile`` (the
        # base-profile spec §1 (4)): a v10 plan reads with an EMPTY base
        # profile, which ``obj8_grade.profile_from_json`` takes as FEET
        # with no plane — §1 (3)'s "a unit with no base plane keeps
        # today's law exactly", so an owner's older plan still replays
        # with the pre-base-read seat.
        #
        # WHAT THE BUMP COSTS, STATED: the accepted window is a rolling
        # four (``PLAN_VERSION - 3``), so 11 RETIRES version 7 — a v7
        # plan (``Part.line``, 2026-09-10bb) no longer replays offline.
        # The base profile is purely ADDITIVE and changes no field the
        # seat reads, so widening the window to ``- 4`` would keep v7
        # alive and lose nothing; the rolling four is kept here because
        # every previous bump retired its oldest the same way.  REPORTED
        # for the owner's ruling (lane ``basepads1``), not decided: if a
        # v7 owner plan is still wanted for replay this is the one line.
        # Version 10 is version 9 plus ``Member.deck_shade_ring`` /
        # ``deck_pier_ratio`` (issue #14): a v9 plan reads with both None
        # and mints as it did.  Version 9 is version 8 plus
        # ``Member.elevated_deck`` (owner
        # RULINGS 2026-09-11a), version 8 is version 7 plus
        # ``RebakePlan.abutments`` (RULINGS
        # 2026-09-10ay) and version 7 is version 6 plus ``Part.line``
        # (2026-09-10bb): an older plan reads as the current one with no
        # abutment and no line object in it — the pre-10ay / pre-10bb seat
        # exactly — so an OWNER's plan from an earlier build still replays
        # offline (``tools/v2_rebake_replay.py``).  Nothing earlier is
        # accepted: those versions changed fields the seat reads.
        if d.get("version") not in (PLAN_VERSION, PLAN_VERSION - 1, PLAN_VERSION - 2,
                                    PLAN_VERSION - 3, PLAN_VERSION - 4, PLAN_VERSION - 5,
                                    PLAN_VERSION - 6, PLAN_VERSION - 7):
            raise ValueError(f"rebake plan version {d.get('version')!r} != {PLAN_VERSION}")
        units = tuple(Unit(
            id=str(u["id"]), anchor=(float(u["anchor"][0]), float(u["anchor"][1])),
            agl_m=float(u["agl_m"]),
            members=tuple(Member(
                id=str(m["id"]), resource=str(m["resource"]),
                authored_path=str(m["authored_path"]), live_path=str(m["live_path"]),
                heading_deg=float(m["heading_deg"]),
                parts=tuple(Part(int(p[0]), int(p[1]), float(p[2]), float(p[3]), float(p[4]),
                                 float(p[5]), (float(p[6]), float(p[7]), float(p[8]),
                                               float(p[9])),
                                 tuple((float(a), float(b), float(c))
                                       for a, b, c in (p[10] if len(p) > 10 else ())),
                                 bool(p[11]) if len(p) > 11 else False,
                                 _rings(p[12] if len(p) > 12 else ()),
                                 float(p[13]) if len(p) > 13 else 0.0)
                            for p in m.get("parts", ())),
                deck_ring=None if m.get("deck_ring") is None
                else tuple((float(a), float(b)) for a, b in m["deck_ring"]),
                deck_top_y=None if m.get("deck_top_y") is None else float(m["deck_top_y"]),
                deck_datum_z=None if m.get("deck_datum_z") is None
                else float(m["deck_datum_z"]),
                deck_kind=str(m.get("deck_kind", "")),
                deck_ends=None if m.get("deck_ends") is None
                else tuple(tuple((float(a), float(b)) for a, b in e)   # type: ignore[misc]
                           for e in m["deck_ends"]),
                deck_profile=tuple((float(s), float(y)) for s, y in m.get("deck_profile", ())),
                deck_evidence=tuple(str(x) for x in m.get("deck_evidence", ())),
                deck_stations=tuple((float(a), float(b), float(c))
                                    for a, b, c in m.get("deck_stations", ())),
                deck_end_stations=tuple((float(a), float(b)) for a, b
                                        in m.get("deck_end_stations", ())),
                plate_y=None if m.get("plate_y") is None else float(m["plate_y"]),
                plate_stations=tuple((float(a), float(b)) for a, b in m.get("plate_stations", ())),
                plate_clearance_m=float(m.get("plate_clearance_m") or 0.0),
                plate_kind=str(m.get("plate_kind") or ""),
                anchor_zero=None if m.get("anchor_zero") is None else float(m["anchor_zero"]),
                deck_spans=_spans_of(m.get("deck_spans")),
                deck_rings=tuple(DeckPiece.from_dict(p) for p in m.get("deck_rings") or ()),
                free_bridge=str(m.get("free_bridge") or ""),
                deck_end_tops=tuple(float(x) for x in m.get("deck_end_tops") or ()),
                deck_end_land=tuple(bool(x) for x in m.get("deck_end_land") or ()),
                deck_end_graded=tuple(bool(x) for x in m.get("deck_end_graded") or ()),
                skirted=bool(m.get("skirted", False)),
                elevated_deck=bool(m.get("elevated_deck", False)),
                deck_shade_ring=None if m.get("deck_shade_ring") is None
                else tuple(tuple(tuple((float(a), float(b)) for a, b in r) for r in poly)
                           for poly in m["deck_shade_ring"]),
                deck_pier_ratio=None if m.get("deck_pier_ratio") is None
                else float(m["deck_pier_ratio"]),
                base_profile=dict(m.get("base_profile") or {}),
                origin=(None if m.get("origin") is None
                        else (float(m["origin"][0]), float(m["origin"][1]))),
                zero_y=float(m.get("zero_y") or 0.0),
                floor_zero=bool(m.get("floor_zero", False)),
            ) for m in u["members"])) for u in d["units"])
        return cls(icao=str(d["icao"]), pack_name=str(d["pack_name"]),
                   pack_root=str(d["pack_root"]), units=units,
                   skipped=tuple((str(a), str(b)) for a, b in d.get("skipped", ())),
                   counts=dict(d.get("counts", {})),
                   contacts=tuple((int(a), int(b)) for a, b in d.get("contacts", ())),
                   abutments=tuple((int(a), int(b)) for a, b in d.get("abutments", ())),
                   authored_seats=tuple(dict(r) for r in d.get("authored_seats", ())),
                   connectors=(None if d.get("connectors") is None else
                               tuple(dict(c) for c in d["connectors"])),
                   flat=None if d.get("flat") is None else FlatDatum.from_dict(d["flat"]),
                   apt_dat=str(d.get("apt_dat") or ""),
                   adapted_frame_pids=tuple(int(q) for q in
                                            d.get("adapted_frame_pids", ()) or ()),
                   origin_tile=(None if d.get("origin_tile") is None
                                else (int(d["origin_tile"][0]),
                                      int(d["origin_tile"][1]))),
                   perimeters=tuple(dict(r) for r in d.get("perimeters", ()) or ()),
                   footprint_groups=tuple((int(p), int(g)) for p, g in
                                          d.get("footprint_groups", ()) or ()),
                   group_seats=tuple(dict(r) for r in d.get("group_seats", ()) or ()))

    @classmethod
    def from_json(cls, text: str) -> "RebakePlan":
        return cls.from_dict(json.loads(text))
