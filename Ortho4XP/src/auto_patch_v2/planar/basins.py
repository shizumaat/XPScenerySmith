"""BASIN / PIT GEOMETRY (M4b, admission rewritten M4d): the pack's own
below-grade facilities, derived from its objects (RULINGS 2026-08-26 "the
cut shape is derived from the objects themselves — region-level, not
structure-level"; 2026-09-04i "admission is by the object's own
geometry, every refusal names its reason"), and how they enter the
planar map — a floor face at the declared floor, a wall band whose crest
is the ground, and the cut they make in every pavement and pad they lie
under.

THE ADMISSION RULE (law ``structures.toml [basin]``; RULINGS 2026-09-04i
04f-2/3, 2026-08-26, 2026-08-25 §2.1/§2.2, 2026-08-28c item 3,
2026-09-01c/e, 2026-09-03b):

1. FLOOR WITNESS — a genuine solid component (thickness ≥
   ``min_solid_thickness_m``, §2.1) whose shell RIM REACHES GRADE — its
   rendered top within ``contact_band_m`` of the local ground, neither
   buried under it (``shell_reaches_grade``) nor passing through it
   (``rim_reaches_grade``; v1's pit seed) — and which carries a FLOOR
   PLATE: near-horizontal solid faces (``floor_plate_normal_y_min``)
   lying ``admission_depth_m`` or more under the LOCAL ground.  The rim
   is the shell's GROUND-CONTACT RING (RULINGS 2026-09-06f): solids of
   the same component above the band are cover or protrusions (a
   tower, a vent) up to ``rim_protrusion_max_fraction`` of its face
   area (LEMD85: 3.4 %, its tower +11.4 m over a 27,000 m2 plate);
   more is a shell through the ground
   (``airport/obj8.py``: a vertex renders at ``DEM(anchor) + agl + y``,
   judged against the ground under it).  Walls without a floor witness
   nothing — REFUSED by resource as "no genuine solid floor" (LEMD's
   flat-plane cargo skirts); a floor whose shell rises through the
   ground is a BUILDING standing on the pack's plane over real relief
   — REFUSED by resource with its height above the ground (LEMD's cargo
   terminal: slab 5.8 m under the local ground, walls 15 m above it).
1b. A FLOOR, NOT A FOOTING (#1950/#1952, ``planar/basin_floor_width``):
   a region whose member plates all keep under ``bank_band_plate_min`` of
   themselves at ``footprint_close_m`` wide and run a wall's length is a
   retaining wall's footing strip (KMCI's border wall), never a pit.
1c. UNDER THE AUTHOR'S GROUND (#1950, ``planar/basin_author_ground``): the
   region's deepest member floor stands ``admission_depth_m`` under the
   pack's own ground plates around its ring, where they read.
2. REGION — the union of the witnessing components' OUTER PLAN
   FOOTPRINTS (spec §24 (4), owner RULINGS 2026-09-13g: the wall face at
   the TOP of the walls, ``FloorWitness.outer``), closed at
   ``footprint_close_m``, one region per connected part.  NO AREA GATE:
   ``min_area_m2`` is reported per basin as a diagnostic.  It was the
   witnesses' footprints CLIPPED BELOW THE GROUND — and that clip is
   taken at ONE plane per component (the DEM under its centroid), so
   every part of the shell standing above that plane was missing from
   the region: at LEMD's T4S pit the modelled road ramp left the cut the
   moment it climbed through 593.00, a 52 x 11 m notch a building pad
   then filled 2.92 m over the ramp.  (The clip is still the ADMISSION's
   evidence — rule 1 reads a floor under the ground.)
3. RIM DIAGNOSTIC — the ring's stations (``rim_sample_step_m`` apart)
   farther than ``footprint_close_m`` from the member OBJECTS' at-grade
   geometry (every component's geometry from ``contact_band_m`` under
   the ground upward) are REPORTED per basin as its open length, never
   a refusal: OTHH's owner-accepted Dewatering pits read 1–2 of 46
   stations open (2.5–3.6 m) where a buried culvert leaves the shell.
   READ ON DEMAND, never in a build (owner RULINGS 2026-10-04x (2);
   ``planar/basin_rim``, ``build_basins(rim_diagnostics=True)``).
4. COVER — the pack's geometry above the contact band over the region
   (EVERY solid component of every object: a roof sheet is cover) is
   REPORTED against ``max_covered_fraction`` (a diagnostic, never a
   refusal).  A covered region is a COVERED PIT — the cover is the
   object, the terrain still needs the cutout under it — UNLESS it is a
   BASEMENT: the floor lies under solid geometry the floor-owning
   objects THEMSELVES hold at or above the ground (a roof, a lid flush
   with the ground: LEMD's v1-sunk cargo sheds) over at least
   ``basement_cover_min`` of the region (RULINGS 2026-09-06c (1): a
   fraction, never an erosion test) — then no pit: the terrain there is
   the building's pad and the pad law governs (``building_pad``);
   REFUSED naming the pads.  Anything less covered is a pit.
5b. THE DATUM (RULINGS 2026-09-09ag, spec §13) — a basin is a SUNKEN
   SOLID: the depth is AUTHORED.  Applied INSIDE rule 1, at the witness
   (``obj8``), so nothing downstream ever sees a datum-relief slab: a
   component witnesses only when its floor stands ``authored_depth_min_m``
   under the placement's OWN render datum (``anchor_z + agl``, its
   rendered y = 0 plane) as well as under the local ground.  REFUSED by
   resource with its authored depth.  An ABSOLUTE cap on the datum's drop
   under the ground was REFUTED (measured): at 1.0 m it refused OTHH's 8
   tunnel objects, whose datum stands 3–8 m under the ground and whose
   floors are authored 15 m down.  Rule 1's local ground is the DEM at
   the component, so a pack authored as ONE FLAT PLANE over real relief
   (LEMD: Aerosoft, 32 m of relief under the terminal) reads an ordinary
   ground-floor slab — authored 0.5 m under its own datum — as 15 m
   under the local ground, with a genuine floor plate, a shell topping
   out in the band and a CLOSED rim.  Measured: OTHH's Drainage /
   Dewatering pits and LEMD's genuine ``Ground-FSX-LEMD37`` basin read
   3.82 / 13.14 / 15.0 / 7.05 m of AUTHORED depth; LEMD's 33 terminal-slab
   basins author 0.22–1.67 m, four of them a "floor" ABOVE their own
   datum.  A datum above the ground never relaxes the gate — the ground
   still governs there (a pit dug through a rise is measured from it).

5. KEPT — the runway family is never cut (``cuts_runway_family``), a
   tunnel structure is never cut (overlap refuses), the ring must have a
   DEM, survive the identity grid and clear its wall band by the gap.

THE FLOOR AND THE RIM (RULINGS 2026-09-06b (1)/(3); ``[cutout]``,
``basin.seat``): the floor is the RENDERED deepest genuine solid of the
members (``DEM(anchor) + agl + y``: the floor plate itself, no margin —
the anchor family is re-seated after the mesh so the plate lands ON it,
``basin.seat = "floor_plate"``); the floor face(s) (role
``tunnel_trench``) are the members' floor plates ⊕ ``floor_overlap_m``
(closed at ``footprint_close_m``); THE CUT HUGS THE WALL (owner RULINGS
2026-09-11t, spec §24 (1)): the at-grade RIM *is* the admitted region —
the shells' footprint below the ground, the object's outer wall face at
its top — set inside it only by ``rim_inset_fraction`` × the shell's
measured plan thickness (2026-09-08a), never widened outward, and the
stand-off that keeps the mesh's wall band distinct comes out of the
FLOOR (:func:`_floors_inside`); the VOID between them is one face (role ``retaining_wall``, exterior = the
rim, holes = the floors) never emitted as a surface — its rim is
emitted as a constrained ring at the ground (the DEM where bare, the
governed ground's value where shared: the rim LEVEL with the apron,
08-28c item 3) and the mesh makes the wall.  The facility CUTS every
pavement and pad it lies under at the rim (08-26: inside a below-grade
region the trench is senior to every pad/building authority;
``cuts_pads``).

THE FLOOR IS THE WHOLE ADMITTED REGION (owner RULINGS 2026-09-14n item 1 /
2026-09-14p, spec §24 (7)).  Once a region is admitted as a pit, the trench
floor covers the region MINUS the rim stand-off; the witnessed plate
DELIMITS NOTHING — it witnesses DEPTH.  (a) The witness is read over the
whole ADMITTED FAMILY: a sibling placement whose deep horizontal plate lies
inside an admitted region contributes it even when its own shell never
reaches grade (the ``buried_components`` skip in ``obj8`` is a pit-SEED
test), and every skipped buried component is NAMED with its area and depth.
(b) Where no plate lies under part of the region the floor still takes
``floor_z``: a rim-level island inside a pit is terrain standing inside the
object's walls.  MEASURED at OTHH 1.0.332 (the owner's read): the ten basins
cut 10–56 % of their regions — basin:6 879 of 4,330 m2, its middle a V-funnel
of raw terrain between two cut ends, because the 2,998 m2 floor slab is a
SIBLING placement skipped as buried.  After: 0.81–0.93 of the region, the
remainder being the 0.5 m wall band the rim needs (:func:`_region_floor`).

THE FLOOR FOLLOWS A RAMP (owner RULINGS 2026-09-13g, spec §24 (5)): a
component of the basin's own shell whose near-horizontal DECK faces climb
from the floor plate to the rim at a drivable grade (``ramp_max_grade``)
is a RAMP CORRIDOR — its plan is a floor face of the trench and the
terrain under it takes the deck's authored elevation minus
``floor_clearance_m`` per station (``constraints/structures.basins``,
``Basin.deck_z_at``), never the one depth.  A bowl's BANK climbs from
floor to rim as well and is refused by its grade; every candidate is
reported in the basin's notes with its reading.  Its ring is RE-NODED at
``ramp_station_m`` along the climb axis before emission (spec §24 (8), owner
RULINGS 2026-09-14s): the constraint half pins vertices that EXIST, and
VHHH's ``basin_floor:5#1`` — 2,794 m2 over 6.9 m of drop — carried four
interior vertices, so the per-station profile came out a four-triangle fan
with a 42 % step at its mouth (:func:`_renode`).

Every vertex is born on the identity grid; the FLOOR is snapped away
from the rim so the gap survives the arrangement's rounding (the M4
``snap_out`` precedent, now applied to the yielding side — the rim may
not move off the wall face, 11t §24 (1)).
"""
from __future__ import annotations

import dataclasses as _dc
import math
import os
import time as _time
import typing as _t
from collections import OrderedDict as _od

import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union
from shapely.strtree import STRtree

from ..airport import authored_seat as _seat
from ..airport import basin_witness as _basin_witness
from ..airport import frame_entry as _fe
from ..airport import obj8
from ..classify import load_rules
from ..classify.roles import Cell, Classification
from ..law import Law
from ..law.tables import role_side
from ..model.airport import Airport
from ..model.frame import XY
from ..model.structures import Basin, Tunnel
from ..model import pulse as _pulse
from . import basin_author_ground as _author_ground
from . import basin_datum as _basin_datum
from . import basin_floor_width as _floor_width
from . import basin_rim as _basin_rim
from . import cut_lines as _cut_lines
from .basin_geometry import (_floors, _floors_inside, _outer, _ramp_axis, _region_floor,
                             _renode, _rim, _snap_ring, shell_thickness_m)
from .cell_knife import knife_cells
from .structure_geometry import rim_standoff, rim_yield_m
from ..geom.parts import polygon_parts_with_area

__all__ = ["BasinStats", "read_objects", "build_basins", "FLOOR_ROLE", "WALL_ROLE"]

FLOOR_ROLE = "tunnel_trench"
WALL_ROLE = "retaining_wall"
RUNWAY_FAMILY = ("runway", "runway_crossing")
_MITRE = dict(join_style="mitre", mitre_limit=2.0)


@_dc.dataclass
class BasinStats:
    """What the basin pass read, made and refused.  ``refused`` carries
    every refusal with its reason and numbers (04i); ``small_regions``
    lists basins ADMITTED under the ``min_area_m2`` diagnostic."""

    objects: obj8.ObjReport | None = None
    object_read_s: float = 0.0
    #: THE AT-GRADE READ, TIMED (owner RULINGS 2026-09-13bp (iii)).  The
    #: rim and cover clips were UNTIMED beside a 6.8e-06 s
    #: ``object_read_s``, so VHHH's 2,626 s planar stage read as a hang.
    #: ``grade_calls`` is the placements asked, ``grade_unions`` the
    #: clip+union actually run (one per distinct ``(resource, planes)``),
    #: ``grade_vertices`` what they consumed.
    grade_geometry_s: float = 0.0
    #: THE REGION LOOP'S OWN UNIONS, TIMED PER SITE (owner 2026-09-13, round
    #: 2).  With the at-grade read memoised and the rim diagnostic indexed,
    #: VHHH's ``build_basins`` was still 1,378 s of a 1,755 s structure
    #: stage, and 1,038 s of it was 634 ``unary_union`` calls made HERE — an
    #: aggregate no report named.  Seconds per call site.
    union_s: dict = _dc.field(default_factory=dict)
    union_n: dict = _dc.field(default_factory=dict)
    grade_calls: int = 0
    grade_unions: int = 0
    grade_vertices: int = 0
    regions: int = 0
    basins: int = 0
    refused: list[str] = _dc.field(default_factory=list)
    small_regions: list[str] = _dc.field(default_factory=list)
    #: §47 (3): every shell whose RIM YIELDED outward because its wall is
    #: thinner than ``cutout.ring_floor_m``, named with its metres.
    rim_yields: list[str] = _dc.field(default_factory=list)
    #: §47 (3) AMENDED (RULINGS 2026-10-10h (2)): every shell with NO wall
    #: face whose band was taken INSIDE its outline, under its banks.
    bank_bands: list[str] = _dc.field(default_factory=list)
    #: EVERY SKIPPED BURIED COMPONENT NAMED (spec §24 (7) (a)): the
    #: object reader's own lines, carried here because the basin report
    #: is where a missing floor plate is looked for.
    buried_named: list[str] = _dc.field(default_factory=list)
    cells_cut: int = 0
    #: the split-level buildings read (``planar/split_level_pit``): one
    #: note per building with an open side, and the pits refused
    split_levels: list[str] = _dc.field(default_factory=list)


#: THE PACK READ ONCE, AND THE BASIN ADMISSION READ FIRST (owner
#: RULINGS 2026-09-10ax (2)): rule 1 — which placements carry a floor
#: witness — lives in ``airport/basin_witness.py`` so the skirt reader
#: and the re-seat plan can ask it BEFORE this region pass runs.  One
#: implementation, memoised on the shared ``ResourceCache``; the name
#: stays here because every caller of the region pass reads it here.
read_objects = _basin_witness.read_objects

def _no_floor_refusals(rep: obj8.ObjReport | None, bl) -> list[str]:
    """Rule 1's refusals, by resource: deep enough but no floor plate (a
    skirt), or a floor whose shell rises through the ground (a building
    standing on the pack's plane)."""
    if rep is None:
        return []
    out = []
    for path, (n, top, depth) in sorted(rep.through_grade.items(), key=lambda kv: -kv[1][1]):
        out.append(f"{os.path.basename(path)} x{n}: its floor lies {-depth:.2f} m under the local "
                   f"ground but the shell carrying it rises {top:.2f} m above the ground (> "
                   f"contact_band_m {bl.contact_band_m}) over more than rim_protrusion_max_fraction "
                   f"{bl.rim_protrusion_max_fraction:.0%} of its face area — a shell through the "
                   f"ground is a building on the pack's plane or a structure standing in a pit, "
                   f"never the pit itself (04i rule 1: a pit's rim tops out at grade; "
                   f"2026-09-06f: a smaller protrusion is cover)")
    for path, (n, top, depth, roofed) in sorted(rep.standing.items(), key=lambda kv: -kv[1][1]):
        out.append(f"{os.path.basename(path)} x{n}: its deepest floor plate lies {-depth:.2f} m "
                   f"under the local ground, {roofed:.0%} of it under the object's own solids, "
                   f"and the object's solid top stands {top:.2f} m above the ground — a thing "
                   f"standing on the ground, whose roofed room below grade is its foundation / "
                   f"footing / basement, never an open pit (§47 (8), issue #551: a pit is open "
                   f"to the sky or deeper than it is tall)")
    for path, (n, drop, depth, authored) in sorted(rep.datum_relief.items(),
                                                   key=lambda kv: -kv[1][1]):
        out.append(f"{os.path.basename(path)} x{n}: its floor reads {-depth:.2f} m under the local "
                   f"ground but only {authored:.2f} m under the placement's OWN render datum "
                   f"(< authored_depth_min_m {bl.authored_depth_min_m}), which itself stands "
                   f"{drop:.2f} m under that ground — a slab sitting on datum relief, not a sunken "
                   f"solid: the depth is the pack's flat plane over real relief, never authored "
                   f"(2026-09-09ag rule 5b)")
    for path, (n, depth) in sorted(rep.implausible_depth.items(), key=lambda kv: kv[1][1]):
        out.append(f"{os.path.basename(path)} x{n}: a solid part is authored {-depth:.2f} m "
                   f"under its own datum, farther than the ground envelope's margin "
                   f"(emit.cockpit.sentinel_drop_m) — a stray authoring part no ground holds, "
                   f"never a basin floor (issue #1685)")
    for path, (n, depth, z_min) in sorted(rep.no_floor.items(), key=lambda kv: kv[1][1]):
        out.append(f"{os.path.basename(path)} x{n}: genuine solids reach {depth:.2f} m under "
                   f"the local ground (rendered {z_min:.2f}) but carry NO floor plate "
                   f"(0 m2 of solid faces with |n_y| >= {bl.floor_plate_normal_y_min} at "
                   f">= {bl.admission_depth_m} m depth) — a skirt, not a pit (04i rule 1)")
    return out


#: How many PLACEMENT-frame at-grade geometries the region loop keeps
#: alive at once (owner RULINGS 2026-09-13bp (ii)).  A ring asks each of
#: its members two or three times in one iteration and rings are disjoint
#: regions, so a window this wide is all the reuse there is — and it
#: bounds the retention that took VHHH's worker to 34.9 GB.  The
#: RESOURCE-level clip and union behind it are memoised for the whole
#: pass on the shared ``ResourceCache``; this only re-applies an affine.
_GRADE_WINDOW = 16

class _LRU:
    """A tiny bounded most-recently-used map (``None`` = miss)."""

    def __init__(self, cap: int) -> None:
        self._cap = cap
        self._d: "_od[str, object]" = _od()

    def get(self, k: str):
        v = self._d.get(k)
        if v is not None:
            self._d.move_to_end(k)
        return v

    def put(self, k: str, v) -> None:
        self._d[k] = v
        self._d.move_to_end(k)
        while len(self._d) > self._cap:
            self._d.popitem(last=False)


class _UnionClock:
    """``frame_entry.union`` with the call SITE named, so the region loop's
    cost is attributable without a profiler (owner 2026-09-13, round 2)
    and so §51 (3)'s fallback rungs are counted against the same name.

    Rows 8 and 9 of §51 (4): every union here reads ``FloorWitness``
    geometry — ``outer``, ``below``, ``plate`` — which is PLACED pack
    geometry and therefore takes Law B's ladder, not a bare
    ``unary_union`` that can abort the tile."""

    def __init__(self, s: dict, n: dict) -> None:
        self._s, self._n = s, n

    def __call__(self, site: str, parts):
        t0 = _time.perf_counter()
        u = _fe.union(parts, f"basins.{site}")
        self._s[site] = self._s.get(site, 0.0) + _time.perf_counter() - t0
        self._n[site] = self._n.get(site, 0) + 1
        return u


def _record_grade(stats: BasinStats, cache: obj8.ResourceCache, bl) -> None:
    """The at-grade read's timer into the report, and the vertex-budget
    REFUSAL naming the pack (owner RULINGS 2026-09-13bp (iii)) — instead
    of 44 silent minutes."""
    st = cache.grade
    stats.grade_geometry_s = st.seconds
    stats.grade_calls = st.calls
    stats.grade_unions = st.unions
    stats.grade_vertices = st.vertices
    if st.over_budget:
        stats.refused.append(
            f"at-grade read REFUSED over the vertex budget: pack {st.pack()} — "
            f"{st.calls} custom objects over {len(st.resources)} resources, "
            f"{st.vertices} vertices, {st.seconds:.1f} s past "
            f"rim_read_vertex_budget = {int(bl.rim_read_vertex_budget)}; the rim and "
            f"cover diagnostics of the regions read after it are EMPTY")


def _with_families(members: _t.Sequence) -> tuple[str, ...]:
    """A pit's ``member_ids``: its witnesses, then the rest of their ANCHOR
    FAMILIES (object-placement spec §18 (5): the placements the author
    lifted with them at the same anchor) — the keep follows the family."""
    ids = [o.id for o in members]
    ids += sorted({i for o in members for i in getattr(o, "family", ())} - set(ids))
    return tuple(ids)


def build_basins(airport: Airport, classification: Classification, law: Law,
                 tunnels: _t.Sequence[Tunnel], objects: _t.Sequence[obj8.PlacedObject],
                 cache: obj8.ResourceCache | None = None,
                 report: obj8.ObjReport | None = None,
                 channels: _t.Sequence = (),
                 claimed: _t.AbstractSet[str] = frozenset(),
                 reads: dict | None = None, rim_diagnostics: bool = False,
                 skip_split: _t.AbstractSet[str] = frozenset()
                 ) -> tuple[Classification, tuple[Basin, ...], BasinStats]:
    """The classification with the basins applied (cells cut, floor and
    wall cells added, the footprints as keep-outs), the records, and the
    stats.  Nothing below grade comes back unchanged; nothing is refused
    without its reason.

    ``channels`` are the OPEN CHANNELS (spec §45 (7); owner RULINGS
    2026-09-15i).  INSIDE an identified corridor the DEM is not a witness
    against the channel: a wall/floor object standing along the axis is
    the channel's witness (1) (c) — "never a basin seed, a sunken road, a
    tunnel-object corridor or a door well" — so its placement is dropped
    here BEFORE the region pass reads it, with its reason.  LGAV measured
    the cost of the alternative: 60 Trench refusals, five passes each
    refusing the same geometry against the DEM it stands 12 m under.

    ``reads`` (issue #362; ``planar/pack_reads.ring_reads``) keeps the
    ring's PACK READINGS across the passes of one build — the rim
    diagnostic, the two cover fractions, the rim report and the ramp
    decks.  Each reads the ring, its members' parsed geometry and the DEM
    and never a cell, so it is keyed on exactly those (the ring's bytes,
    the member placements) and a ring another pass derives differently is
    read afresh.  The caller scopes ``reads`` to one object list, DEM, law
    and cache; without it every reading is made here, as before.

    ``rim_diagnostics`` (owner RULINGS 2026-10-04x (2), issue #362) asks
    for the two rim readings of ``planar/basin_rim`` in each basin's
    notes.  A BUILD does not: they are notes and never a refusal, they are
    the only readers of the members' at-grade LINEWORK, and without them
    this pass reads the at-grade POLYGONS alone (the basement test).  The
    cells, the rings and every refusal are the same either way.

    ``skip_split``: the record ids (``SplitLevel.id``) of the split-level
    buildings laid on STOREY PADS (``planar/storey_pad``, #2062; read once
    in ``planar/build``): no pit is cut under them."""
    reads = {} if reads is None else reads

    def once(key: tuple, read: _t.Callable[[], object]):
        if key not in reads:
            reads[key] = read()
        return reads[key]
    stats = BasinStats()
    uu = _UnionClock(stats.union_s, stats.union_n)
    bl = law.tables.structures.basin
    co = law.tables.structures.cutout
    if bl.floor != "deepest_solid" or bl.rim != "ground" or bl.seat != "floor_plate":
        raise ValueError(f"basin.floor {bl.floor!r} / rim {bl.rim!r} / seat {bl.seat!r}: only "
                         "'deepest_solid' / 'ground' / 'floor_plate' are generated")
    if co.emit_wall_band:
        raise ValueError("cutout.emit_wall_band = true: only false is generated (RULINGS "
                         "2026-09-06b (1): no wall band, the mesh makes the wall)")
    stats.refused.extend(_no_floor_refusals(report, bl))
    if report is not None:
        stats.buried_named = list(report.buried_named)
    # THE SHELL IS NEVER A BASIN (spec §33 (6); owner RULINGS 2026-09-15g).
    # ``claimed`` is ``airport/object_cut.cut_placement_ids`` — the ONE
    # derivation of "this placement is the author's CUT GEOMETRY" — and a
    # claimed placement's floor witness is the tunnel's own floor plate,
    # not a pit's.  Before §33 (6) every VHHH tunnel shell arrived here as
    # a basin (``tunnel_objects.py``'s witness hand-off sent it), which is
    # why no reader could see the class at all.
    witnessed = [o for o in objects if o.witnesses and o.id not in claimed]
    stats.refused.extend(
        f"{o.id} {o.path.rsplit('/', 1)[-1]}: claimed by the §33 (6) object cut — the pack's "
        f"own trench geometry, not a pit"
        for o in objects if o.witnesses and o.id in claimed)
    # ...NOR A SHELL STANDING UP OUT OF ITS GROUND (issue #942): rule 1's
    # rim read against the ground the author placed it on as well as the
    # centroid's — KSEZ's rock formations, terrain skins over real relief
    cache = cache or obj8.ResourceCache(bl.min_solid_thickness_m, _fe.quantum(law))
    witnessed, standing = _basin_datum.standing_out_of_ground(
        witnessed, cache, bl.contact_band_m, bl.rim_protrusion_max_fraction)
    stats.refused.extend(standing)
    # ...AND A CHANNEL'S OWN WALL/FLOOR OBJECT IS NEVER A BASIN EITHER
    # (spec §45 (7), scoped by §45 (11)) — but NOT HERE ANY MORE.  Under
    # §45 (13) (d) AMENDED (owner RULINGS 2026-09-15aw) the channels are
    # identified AFTER this pass has built its basins, so the claim is a
    # POST-FILTER on a BUILT basin (``channel_swallowing`` below, applied
    # before the cut): a pit beside the corridor keeps its basin (§45
    # (11)) — LGAV's ``basin:2``/``basin:3`` — and a pit that never gets
    # built cannot be a channel's wall, which is the round-5 defect the
    # amendment names.
    if not witnessed:
        cells = list(classification.cells)
        return _apply_pits(classification, cells, [Polygon(c.ring, c.holes) for c in cells],
                           *_split_pits(airport, classification, law, objects, cache, [], [],
                                        [], [], stats, skip_split), law, bl, stats)
    u = uu("regions", [_outer(w) for o in witnessed for w in o.witnesses])
    u = u.buffer(bl.footprint_close_m, **_MITRE).buffer(-bl.footprint_close_m, **_MITRE)
    parts = [g for g in shapely.get_parts(u) if g.geom_type == "Polygon" and not g.is_empty]
    stats.regions = len(parts)
    rings = [Polygon(g.exterior.coords) for g in sorted(parts, key=lambda g: -g.area)]

    cells = list(classification.cells)
    polys = [Polygon(c.ring, c.holes) for c in cells]
    runway_u = uu("runway_u", [p for p, c in zip(polys, cells) if c.role in RUNWAY_FAMILY]) \
        if any(c.role in RUNWAY_FAMILY for c in cells) else None
    tunnel_u = uu("tunnel_u", [p for p, c in zip(polys, cells) if c.kind == "structure"]) \
        if any(c.kind == "structure" for c in cells) else None
    pads = [(p, c.ref) for p, c in zip(polys, cells) if c.role == "building"]
    boxed = [o for o in objects if o.plan_bbox is not None]
    box_tree = STRtree([o.plan_bbox for o in boxed]) if boxed else None
    # ── THE AT-GRADE READ (owner RULINGS 2026-09-13bp (i)/(ii)) ──────────
    # The clip + union is memoised per RESOURCE on the shared cache; what
    # is left here is the placement affine, which is cheap.  These two are
    # a small BOUNDED window over the ring's own members (a ring asks for
    # the same placement three times) — never one ~25 MB geometry per
    # placement retained to the end of the pass (VHHH: 2.2 -> 10.0 GB in
    # 7 minutes, the app's worker 34.9 GB).
    cache.grade.vertex_budget = int(bl.rim_read_vertex_budget)
    grade_cache: _LRU = _LRU(_GRADE_WINDOW)
    cover_cache: _LRU = _LRU(_GRADE_WINDOW)

    def grade_of(o) -> tuple:
        v = grade_cache.get(o.id)
        if v is None:
            v = obj8.at_grade_geometry(o, cache, airport.dem.z, bl.contact_band_m,
                                       linework=rim_reader is not None)
            grade_cache.put(o.id, v)
        return v

    # ── THE RIM DIAGNOSTICS ARE ON DEMAND (owner RULINGS 2026-10-04x (2))
    # THE ONE SITE the switch is read: no reader, no linework — the
    # at-grade read above is then the polygons alone.
    rim_reader: _basin_rim.RimReader | None = _basin_rim.RimReader(
        lambda o: grade_of(o)[0], _LRU(_basin_rim.TREE_WINDOW), once,
        lambda g: _ll(airport, g), bl.rim_sample_step_m,
        bl.footprint_close_m) if rim_diagnostics else None

    # ── THE RING IS THE WINDOW (RULINGS 2026-09-17k (a), lane
    # ``v2doorwellperf``) ─────────────────────────────────────────────
    # Both cover readings are used ONLY as ``u.intersection(ring)``, so
    # asking for the read already restricted to the ring is the same set.
    # It is worth asking: on OTHH's 2026-09-16 pack the seating update
    # consolidated 4,343 resources into 1,247 much heavier meshes (104
    # ``.obj`` over 5 MB), so ONE placement's whole above-grade footprint
    # is a multipolygon of tens of thousands of parts and ``uu("cover",
    # ...)`` over every placement whose plan bbox touches a ring ran the
    # stage past 40 min at 28.6 GB (``basins.py`` union of whole-object
    # covers, attributed by ``kill -ABRT``).  The window costs nothing
    # extra: ``obj8`` applies it at component granularity and the clip
    # itself stays memoised per ``(resource, component, plane)``.
    def cover_in(o, ring, key: str):
        v = cover_cache.get(key)
        if v is None:
            v = (obj8.above_grade_footprint(o, cache, airport.dem.z, bl.contact_band_m,
                                            within=ring),)
            cover_cache.put(key, v)
        return v[0]

    grid = law.tables.emit.identity.min_distinct_spacing_m
    # ── §24 (7) (a): THE BURIED PLATES OFFERED TO THE REGIONS ─────────
    # A component whose shell never reaches grade seeds no pit (no rim),
    # but its deep plate witnesses inside a region another placement's
    # shell admitted (``airport/obj8.py``).  Indexed once; a ring takes
    # the plates that lie in it.
    buried_wits = [(o, w) for o in objects for w in getattr(o, "buried", ())]
    buried_tree = STRtree([w.plate for _, w in buried_wits]) if buried_wits else None
    basins: list[Basin] = []
    new_cells: list[tuple[str, str, Polygon, tuple[tuple[XY, ...], ...]]] = []
    knives: list[Polygon] = []
    wall_len = float(load_rules().service.retaining_wall_min_length_m)   # #1952: a wall's length
    _ground: list = []

    def ground():
        """The author's ground (``airport/below_grade_witness``), read once."""
        if not _ground:
            from ..airport.below_grade_witness import ground_of
            _ground.append(ground_of(airport, objects, cache, law))
        return _ground[0]
    for k, ring in enumerate(_pulse.each(rings, "basin rings (at-grade read)", "rings")):
        bid = f"basin:{k}"
        site = _ll(airport, ring)
        members = [o for o in witnessed if any(_outer(w).intersects(ring) for w in o.witnesses)]
        wits = [w for o in members for w in o.witnesses if _outer(w).intersects(ring)]
        member_ids = {o.id for o in members}
        rk, mk = ring.wkb, tuple(o.id for o in members)
        # A PIT NEEDS A FLOOR (#1950/#1952): read on the MEMBER witnesses,
        # before §24 (7) (a)'s buried plates join them
        footing = _floor_width.footing_refusal(
            bid, ring.area, wits, bl.footprint_close_m, bl.bank_band_plate_min,
            wall_len, site,
            [f"{o.id} {os.path.basename(o.path)}#{w.comp_index}" for o in members
             for w in o.witnesses if _outer(w).intersects(ring)])
        if footing is not None:
            stats.refused.append(footing)
            continue
        # ...AND STANDS UNDER THE AUTHOR'S GROUND, not only our DEM (#1950)
        shallow = _author_ground.author_ground_refusal(bid, ring, wits, member_ids,
                                                       ground(), law, site)
        if shallow is not None:
            stats.refused.append(shallow)
            continue
        # §24 (7) (a): a sibling's buried plate inside this admitted region
        # is a floor witness OF THIS PIT — it witnesses depth, it does not
        # delimit the floor (that is the region, below)
        taken = []
        if buried_tree is not None:
            for i in buried_tree.query(ring, predicate="intersects"):
                o, w = buried_wits[int(i)]
                if w.plate.intersection(ring).area >= grid * grid:
                    taken.append((o, w))
        wits.extend(w for _, w in taken)
        buried_note = ("buried plates taken from the admitted family (§24 (7) (a)): "
                       + "; ".join(f"{os.path.basename(o.path)} {w.plate_area_m2:.0f} m2 "
                                   f"at {w.z_min:.2f}" for o, w in taken)) if taken else \
            "no buried sibling plate inside the region (§24 (7) (a))"
        plate = uu("wits.plate", [w.plate for w in wits]).intersection(ring).area
        # ── rule 4: cover — reported; basement → the pad ──────────────
        def cover() -> float:
            covering = []
            for i in box_tree.query(ring, predicate="intersects"):
                o = boxed[int(i)]
                cv = cover_in(o, ring, f"{o.id}@{k}")
                if cv is not None:
                    covering.append(cv)
            return uu("cover", covering).area / ring.area if covering else 0.0

        def own_cover() -> float | None:
            owning = [g1 for g1 in (grade_of(o)[1] for o in members) if g1 is not None]
            return uu("own_cover", owning).intersection(ring).area / ring.area \
                if owning else None
        cov = 0.0 if box_tree is None else once(("cover", rk), cover)
        # NOT windowed: the own-cover read is shared with the rim tree
        # through ``grade_of``'s LRU across rings, and a ring-shaped read
        # would forfeit that reuse.  Windowing it was measured WORSE on
        # OTHH (RULINGS 2026-09-17k MEASURED, third path).
        own = once(("own_cover", rk, mk), own_cover)
        cov_own = 0.0 if own is None else own
        # THE BASEMENT TEST IS A FRACTION (RULINGS 2026-09-06c (1)): own
        # cover of at least basement_cover_min = a basement; less = a pit,
        # covered or open.  The 04i erosion test ("wholly covered to
        # within a sliver") fired at 38 % on LEMD building16's 2 m2
        # regions — a sliver-wide remainder erodes to nothing.
        if own is not None and cov_own >= bl.basement_cover_min:
            pad_refs = sorted(ref for p, ref in pads if p.intersects(ring))
            stats.refused.append(
                f"{bid}: {ring.area:.0f} m2, floor plate {plate:.0f} m2, {cov_own:.0%} under its own "
                f"objects' solids at or above the ground (>= basement_cover_min "
                f"{bl.basement_cover_min:.0%}) — a BASEMENT, not a pit: the terrain there is the "
                f"building's pad ({', '.join(pad_refs) if pad_refs else 'no pad cell'}) under the "
                f"pad law (04i rule 4) at {site}")
            continue
        # ── rule 5: never the runway family ───────────────────────────
        if runway_u is not None and ring.intersects(runway_u) and \
                ring.intersection(runway_u).area > 1e-6:
            stats.refused.append(f"{bid}: {ring.area:.0f} m2 reaches the runway family "
                                 f"(cuts_runway_family = false) at {site}")
            continue
        # R_est along the ring; the deepest genuine solid of the members
        rest = _rim_estimate(airport, ring, bl.rim_sample_step_m)
        if rest is None:
            stats.refused.append(f"{bid}: no DEM along the ring at {site}")
            continue
        # THE FLOOR = the rendered deepest genuine solid: the floor plate
        # itself (2026-09-06b (3); the plate seat below puts it there)
        deepest = min((o for o in members if o.solid_min_z is not None),
                      key=lambda o: o.solid_min_z)
        smin_z = float(deepest.solid_min_z)
        floor_z = smin_z
        # RULE 5b (RULINGS 2026-09-09ag, spec §13) is applied at its
        # SINGLE DERIVATION SITE — the floor witness (``obj8``, where the
        # component's own ground and the placement's render datum are both
        # in hand), so a datum-relief slab never founds a region, never
        # enters the below-grade seat skip and never takes a plate seat.
        # What is recorded here is the region-level reading of it.
        datum_z = float(deepest.base_z)        # the reading's zero plane (§18 (5))
        datum_drop = rest - datum_z
        # the floor face(s): the members' floor plates ⊕ floor_overlap_m,
        # closed at footprint_close_m, on the identity grid
        plates_u = uu("plates_u", [w.plate for w in wits]).intersection(ring)
        floors = _floors(plates_u, co.floor_overlap_m, bl.footprint_close_m, grid)
        if not floors:
            stats.refused.append(f"{bid}: {ring.area:.0f} m2 — no floor plate ({plate:.0f} m2) "
                                 f"survives the identity grid ({grid} m) at {site}")
            continue
        # §47 (1): THE RIM IS THE SHELLS' OUTER FACE — ``ring`` itself,
        # which IS "the object's outer wall face at its top" (`_rim`'s own
        # docstring).  ``rim_standoff`` now returns inset 0 for every shell
        # at or above the lattice floor, so the 09-08a inward set retires
        # and the floor is trimmed to clear the rim by the shell's own
        # thickness.  §47 (3): a shell THINNER than ``ring_floor_m`` cannot
        # hold two distinct rings, so the RIM YIELDS OUTWARD by
        # ``ring_floor_m − t`` (the floor stays on the inner face) — the
        # yield is named per basin below.
        shell_t = shell_thickness_m(ring, plates_u, grid,
                                    law.tables.structures.tunnel.object.wall_face_max_thickness_m)
        inset, standoff = rim_standoff(shell_t, co)
        # §47 (3) AMENDED (owner RULINGS 2026-10-10h (2)): a shell with NO
        # vertical wall face at its rim — sloped banks, measured thinner
        # than the thinnest solid the reader admits — keeps its rim ON the
        # object's outline and takes the wall band INSIDE it, under the
        # banks, so the ground meets the object's top edge with no slot.
        # Only a shell too narrow to hold a floor ring inside its outline
        # falls back to the outward yield (the degenerate rule, named).
        # THE DEGENERATE RULE (``bank_band_plate_min``): the band goes
        # inside only while the floor inside still keeps that share of
        # the witnessed plate — a well narrower than two bands (OTHH's
        # jetway rotunda wells: 1 m² of a 32 m² plate left) keeps the
        # outward yield, since a band inside would leave a mesh that is
        # all wall.
        no_face = shell_t < bl.min_solid_thickness_m
        yields = ([0.0, rim_yield_m(shell_t, co)] if no_face
                  else [rim_yield_m(shell_t, co)])
        rim = trimmed = None
        plate_kept = 0.0
        for yield_m in yields:
            rim = _rim(ring if yield_m <= 1e-9 else ring.buffer(yield_m, **_MITRE), 0.0, grid)
            if rim is None:
                continue
            trimmed = _floors_inside(floors, rim, standoff, grid)
            plate_kept = (uu("plate_kept", trimmed).intersection(plates_u).area / plate
                          if trimmed and plate > 0.0 else 0.0)
            if trimmed and (yield_m > 1e-9 or plate_kept >= bl.bank_band_plate_min):
                break
        band_inside = no_face and yield_m <= 1e-9
        if band_inside:
            stats.bank_bands.append(f"{bid}: no wall face (shell {shell_t:.2f} m < "
                                    f"min_solid_thickness_m {bl.min_solid_thickness_m}) — the "
                                    f"rim is the outline and the {standoff:.3f} m band is "
                                    f"taken inside it, under the banks ({plate_kept:.0%} of "
                                    f"the plate kept; §47 (3) amended)")
        elif yield_m > 1e-9:
            stats.rim_yields.append(f"{bid}: shell {shell_t:.2f} m thick is under the lattice floor "
                               f"{co.ring_floor_m:.4f} m — rim_yield {yield_m:.3f} m outward "
                               f"(§47 (3); the floor stays on the inner face"
                               + (f"; DEGENERATE: no wall face, but no floor survives the "
                                  f"band inside the outline — {plate_kept:.0%} of the "
                                  f"plate kept, under bank_band_plate_min "
                                  f"{bl.bank_band_plate_min:.0%}" if no_face else "") + ")")
        if rim is None:
            stats.refused.append(f"{bid}: the rim (shell {shell_t:.2f} m thick, rim_yield "
                                 f"{yield_m:.3f}) does not survive the identity grid "
                                 f"({grid} m) at {site}")
            continue
        # THE STAND-OFF COMES OUT OF THE FLOOR (§24 (1)), never out of the
        # cut's outline: the rim is the wall face and the floor is trimmed
        # to clear it by the mesh wall band's width
        # ── §24 (5): THE FLOOR FOLLOWS A RAMP ─────────────────────────
        # The shell's own deck climbing from the floor to the rim is a
        # RAMP: the terrain under it is part of the trench (so the cut
        # reaches it at all) and follows the deck per station
        # (``constraints/structures.basins``), never the one depth.
        ramps: list[tuple[Polygon, list]] = []
        for o in members:
            idx = [w.comp_index for w in o.witnesses
                   if w.comp_index >= 0 and _outer(w).intersects(ring)]
            if not idx:
                continue
            ramps.extend(once(
                ("ramps", o.id, tuple(idx), floor_z, rest),
                lambda: _basin_witness.ramp_decks(o, cache, idx, floor_z, rest,
                                                  bl.contact_band_m,
                                                  bl.floor_plate_normal_y_min, grid,
                                                  bl.ramp_max_grade)))
        if not trimmed:
            stats.refused.append(f"{bid}: no floor plate ({plate:.0f} m2) survives the "
                                 f"stand-off {standoff:.2f} m inside the rim (shell "
                                 f"{shell_t:.2f} m thick) at {site}")
            continue
        floor_trim_m2 = sum(f.area for f in floors) - sum(f.area for f in trimmed)
        floors = trimmed
        # the ramp corridors become floor faces of their own, the plate's
        # floor keeping every metre it already had (``ring`` — the plate
        # seat's stations, 09ac (2) — is the plate face's, untouched)
        plate_floor_u = uu("plate_floor", floors)
        ramp_floors: list[Polygon] = []
        ramp_faces: list[tuple] = []
        renoded = 0
        for r in ramps:
            if not r["admitted"]:
                continue
            # §24 (8): the corridor's own climb axis, so the floor faces
            # carry a vertex per station for §24 (5)'s per-station pins
            ax = _ramp_axis(r["faces"])
            for part in polygon_parts_with_area(r["ring"].intersection(rim).difference(plate_floor_u)):
                for f in _floors_inside([part], rim, standoff, grid):
                    if f.area < grid * grid:
                        continue
                    if ax is not None:
                        g2 = _renode(f, ax, bl.ramp_station_m, grid)
                        renoded += len(g2.exterior.coords) - len(f.exterior.coords)
                        f = g2
                    ramp_floors.append(f)
        # THE PUBLISHED DECK IS THE DECK OVER THE FLOOR IT GOVERNS.  A
        # corridor read off the shell runs past the trench — over the pit's
        # own floor plate at its foot, and out beyond the rim — and a face
        # there would state a profile for terrain no basin row owns (at
        # LEMD 78 of 138 deck vertices then read "buried" against the APRON
        # over them, −8.91 m, which is the wall, not the ramp).
        if ramp_floors:
            gov = uu("ramp_gov", ramp_floors).buffer(grid, **_MITRE)
            for r in ramps:
                if not r["admitted"]:
                    continue
                ramp_faces.extend(t for t in r["faces"]
                                  if gov.covers(Point(sum(q[0] for q in t) / 3.0,
                                                      sum(q[1] for q in t) / 3.0)))
        if tunnel_u is not None and rim.buffer(grid).intersects(tunnel_u):
            # a sunken road (2026-09-08b/c Law B) is a STRUCTURE before this
            # pass runs: its plate is never a basement, by ORDER (spec §4)
            owner = next((t.id for t in tunnels if t.source != "osm" and len(t.axis) >= 2
                          and LineString(t.axis).buffer(t.half_width_m + grid).intersects(rim)),
                         None) if len(tunnels) else None
            stats.refused.append(f"{bid}: {ring.area:.0f} m2 overlaps a tunnel structure "
                                 f"({owner or 'a bore ramp'}; structures are never cut) at {site}")
            continue
        # ── §24 (7): THE FLOOR IS THE WHOLE ADMITTED REGION ───────────
        # The plate floors above are the ADMISSION's evidence and the
        # gates they pass (the identity grid, the stand-off) still refuse
        # the basin; what the trench EMITS is the region minus the rim
        # stand-off, the ramp corridors carved out of it.
        plate_floor_m2 = sum(f.area for f in floors)
        floors = _region_floor(rim, standoff, ramp_floors, grid)
        if not floors:
            stats.refused.append(f"{bid}: {ring.area:.0f} m2 — the region floor (rim minus the "
                                 f"{standoff:.2f} m stand-off, §24 (7)) does not survive the "
                                 f"identity grid ({grid} m) at {site}")
            continue
        # §45 (7)/(11) ON THE BUILT BASIN (amended (13) (d)): this basin
        # IS a channel's own wall/floor only if its region lies inside
        # that channel's corridor AND every member is one of its (1) (c)
        # witnesses.  Refused HERE — before the knife and the cells — so
        # a swallowed basin cuts nothing.
        if channels:
            from .channel_claims import channel_swallowing
            _cid = channel_swallowing(channels, ring, [o.id for o in members])
            if _cid:
                stats.refused.append(
                    f"{bid}: {ring.area:.0f} m2 at {site} lies inside {_cid} and every member "
                    f"is one of its §45 (1) (c) wall/floor witnesses — the channel's own "
                    f"trench, never a pit (§45 (7)/(11))")
                continue
        all_floors = floors + ramp_floors
        void = rim.difference(uu("void", all_floors))
        floor_ref, wall_ref = f"basin_floor:{k}", f"basin_wall:{k}"
        for j, f in enumerate(all_floors):
            # the region floor carries the ramp corridors as HOLES (§24 (7)):
            # they govern their own ground per station (§24 (5))
            new_cells.append((FLOOR_ROLE, floor_ref if j == 0 else f"{floor_ref}#{j}", f,
                              tuple(tuple(h.coords)[:-1] for h in f.interiors)))
        for part in polygon_parts_with_area(void):
            new_cells.append((WALL_ROLE, wall_ref, part,
                              tuple(tuple(h.coords)[:-1] for h in part.interiors)))
        knives.append(rim)
        kind = "covered pit" if cov > 0.0 else "pit"
        floor_area = sum(f.area for f in all_floors)
        # THE SEAT THE DESIGN IMPLIES (2026-09-06b (3)): the family's plate
        # y (the deepest member's, relative to its rendered y = 0 plane);
        # an anchor INSIDE the floor renders on the floor after the mesh,
        # one outside on its own ground — the post-mesh seat measures it
        plate_y = smin_z - deepest.base_z
        a_pt = Point(deepest.xy)
        inside = any(f.contains(a_pt) for f in floors)
        mesh_pred = floor_z if inside else float(deepest.anchor_z)
        seat_expect = floor_z - (mesh_pred + deepest.agl_m + plate_y)
        # AUTHORED TO THE CUT (object-placement spec §18 (3)): the rim at
        # the AUTHORED seat over the terrain the floor row cuts under the
        # anchor (the floor stands ``floor_clearance_m`` under the plate,
        # §24 (2)) against the ring's ground.  The author STATED a seat
        # only where he lifted the pit: a plain placement stands on the
        # terrain by definition and seats as its law always did.
        rim_cut = _seat.rim_over(mesh_pred - (bl.floor_clearance_m if inside else 0.0),
                                 deepest.agl_m, rest) if deepest.ground_seated else None
        prot = max(wits, key=lambda w: w.protrusion_fraction)
        notes = [kind, f"{len(members)} object(s)", f"floor plate {plate:.0f} m2",
                 f"shell {shell_t:.2f} m thick: the rim IS its OUTER FACE (§47 (1); 11t §24 (1) "
                 f"THE CUT HUGS THE WALL, never widened)"
                 + (f", rim_yield {yield_m:.3f} m OUTWARD (§47 (3): the shell is thinner than the "
                    f"lattice floor {co.ring_floor_m:.4f} m, so the floor stays on the inner face "
                    f"and the rim yields)" if yield_m > 1e-9 else "")
                 + (f", NO WALL FACE: the rim stays on the outline and the band is taken "
                    f"INSIDE it under the banks — no slot (§47 (3) amended, RULINGS "
                    f"2026-10-10h (2))" if band_inside else "")
                 + f", band {standoff:.2f} m taken out of the floor ({floor_trim_m2:.0f} m2 "
                 f"trimmed, §47 (1))",
                 f"covered {cov:.0%} (own {cov_own:.0%}; diagnostic max {bl.max_covered_fraction:.0%})",
                 *(rim_reader.notes(ring, rim, members) if rim_reader is not None
                   else (_basin_rim.ON_DEMAND,)), buried_note,
                 f"rendered deepest solid {smin_z:.2f} = the floor",
                 f"datum {datum_z:.2f} stands {datum_drop:+.2f} m under the ring's ground; "
                 f"authored depth {datum_z - smin_z:.2f} of {rest - smin_z:.2f} m below grade "
                 f"(>= authored_depth_min_m {bl.authored_depth_min_m}, 09ag rule 5b)",
                 (f"rim protrusion {prot.protrusion_fraction:.1%} of the shell's face area above "
                  f"the contact band, top +{prot.protrusion_top_m:.2f} m (<= "
                  f"rim_protrusion_max_fraction {bl.rim_protrusion_max_fraction:.0%}, 2026-09-06f: "
                  f"cover, not the rim)") if prot.protrusion_fraction > 0.0
                 else "rim tops out in the contact band",
                 f"floor faces {len(all_floors)} ({floor_area:.0f} m2 of {ring.area:.0f} m2 "
                 f"region)",
                 f"THE FLOOR IS THE WHOLE ADMITTED REGION (§24 (7)): the witnessed plates "
                 f"({plate:.0f} m2, floor faces {plate_floor_m2:.0f} m2) witness the depth; the "
                 f"trench floor is the rim minus the {standoff:.2f} m stand-off "
                 f"({rim.buffer(-standoff, **_MITRE).area:.0f} m2 of the {rim.area:.0f} m2 rim) — "
                 f"{floor_area:.0f} m2, {floor_area / ring.area:.0%} of the region",
                 (f"ramp corridors {len(ramp_floors)} ({sum(f.area for f in ramp_floors):.0f} m2, "
                  f"{len(ramp_faces)} deck face(s)): the floor under them follows the deck "
                  f"per station (13g §24 (5)), re-noded at ramp_station_m "
                  f"{bl.ramp_station_m} m along the climb axis (+{renoded} vertices, §24 (8)); "
                  f"floor ring vertices "
                  + "/".join(str(len(f.exterior.coords) - 1) for f in ramp_floors)
                  if ramp_floors
                  else "no ramp corridor: the one depth stands everywhere (§24 (5))"),
                 "deck candidates: " + ("; ".join(
                     f"{r['area_m2']:.0f} m2 rise {r['rise_m']:.2f} m over run {r['run_m']:.1f} m "
                     f"= grade {r['grade']:.2f} — "
                     + ("RAMP" if r["admitted"] else f"refused ({r['reason']})")
                     for r in ramps) or "none"),
                 f"anchor {'INSIDE' if inside else 'outside'} the floor: plate y {plate_y:+.2f}, "
                 f"seat expect {seat_expect:+.2f} m",
                 *([f"authored seat {deepest.agl_m:+.2f} m, a lift of the shell's own depth read "
                    f"ground-seated: the rim stands {rim_cut:+.2f} m over the ring's ground on "
                    f"the cut floor "
                    + ("— AUTHORED TO THE CUT, the seat is kept"
                       if _seat.rim_in_band(rim_cut, bl.authored_rim_tol_m)
                       else "— re-seated onto its floor plate")
                    + f" (authored_rim_tol_m {bl.authored_rim_tol_m}, object-placement §18 (3))"]
                   if rim_cut is not None else [])]
        # #2356: the faces the pack draws along the cut's edges; the emitted
        # rings go onto their lines (``emit/wall_weld``)
        outline, faces, drawn = _cut_lines.cut_faces(airport, ring, objects, cache, law,
                                                        floor_z)
        if faces:
            notes.append(_cut_lines.note(faces))
        if ring.area < bl.min_area_m2:
            notes.append(f"under the diagnostic min_area_m2 {bl.min_area_m2:.0f} (admitted, 04i)")
            stats.small_regions.append(f"{bid} {ring.area:.0f} m2 at {site}")
        basins.append(Basin(bid, tuple(sorted({o.path for o in members})), floor_z,
                            floor_ref, wall_ref, tuple(floors[0].exterior.coords)[:-1],
                            tuple(rim.exterior.coords)[:-1], rest, smin_z, smin_z - rest,
                            cov, float(floor_area), _ll_pair(airport, ring), tuple(notes),
                            float(plate), kind, tuple(ring.exterior.coords)[:-1],
                            _with_families(members), float(plate_y),
                            str(deepest.id), inside,
                            float(seat_expect), float(deepest.agl_m),
                            tuple(tuple(f.exterior.coords)[:-1] for f in ramp_floors),
                            tuple(ramp_faces),
                            tuple(tuple(_lonlat(airport, x, y)
                                        for x, y in tuple(f.exterior.coords)[:-1])
                                  for f in ramp_floors),
                            tuple(tuple(_lonlat(airport, q[0], q[1]) + (q[2],) for q in t)
                                  for t in ramp_faces),
                            rim_cut_m=None if rim_cut is None else float(rim_cut),
                            faces=tuple(faces), drawn_faces=tuple(drawn),
                            outline=tuple(outline) if faces else ()))
    _record_grade(stats, cache, bl)
    return _apply_pits(classification, cells, polys,
                       *_split_pits(airport, classification, law, objects, cache, polys,
                                    basins, new_cells, knives, stats, skip_split), law, bl, stats)


def _split_pits(airport, classification, law, objects, cache, polys, basins, new_cells,
                knives, stats, skip=frozenset()):
    """``(basins, new cells, knives)`` with the split-level buildings'
    pits added (``planar/split_level_pit``; none under a placement of
    ``skip``, a storey shell's), their notes in ``stats``."""
    from .split_level_pit import split_level_pits
    cells = list(classification.cells)
    polys = polys or [Polygon(c.ring, c.holes) for c in cells]
    sb, sc, sk, notes, refused = split_level_pits(
        airport, cells, polys, law, objects, cache or obj8.ResourceCache(
            law.tables.structures.basin.min_solid_thickness_m, _fe.quantum(law)),
        _next_number(basins), knives, FLOOR_ROLE, WALL_ROLE, RUNWAY_FAMILY, skip=skip)
    stats.split_levels.extend(notes)
    stats.refused.extend(refused)
    return list(basins) + sb, list(new_cells) + sc, list(knives) + sk


def _next_number(basins) -> int:
    """The first basin number no basin holds.  A region basin is numbered
    by its ring, refused rings included, so ``len(basins)`` reused a held
    number (#1934 R5: ELLX's split-level pit and a region basin both
    ``basin_floor:4``, and the constraints pooled the two floors by ref)."""
    return 1 + max((int(str(b.id).rsplit(":", 1)[1]) for b in basins), default=-1)


def _apply_pits(classification, cells, polys, basins, new_cells, knives, law, bl, stats):
    """The classification with every pit applied: each cell cut flush at
    the rims (``knives``), the floor and wall cells added, the rims kept
    out -- and the records."""
    uu = _UnionClock(stats.union_s, stats.union_n)
    stats.basins = len(basins)
    if not basins:
        return classification, (), stats
    knife = uu("knife", knives)
    # ONE knife for every structure (``planar/cell_knife``): a standing
    # cell is cut FLUSH at the rim, a §53 gap piece stands off it
    out_cells, n_cut = knife_cells(
        cells, polys, knife, law, RUNWAY_FAMILY, cut_pads=bool(bl.cuts_pads),
        mark="basin_cut",
        new_cells=[Cell(0, role, ref, tuple(poly.exterior.coords)[:-1], holes, None, None,
                        role_side(law, role), "structure", {})
                   for role, ref, poly, holes in new_cells])
    stats.cells_cut += n_cut
    cl = _dc.replace(classification, cells=tuple(out_cells),
                     keepouts=tuple(classification.keepouts)
                     + tuple(tuple(k.exterior.coords)[:-1] for k in knives),
                     stats={**dict(classification.stats), "basins": len(basins),
                            "basin_cells_cut": stats.cells_cut,
                            "basins_refused": len(stats.refused)})
    return cl, tuple(basins), stats


def _rim_estimate(airport: Airport, ring: Polygon, step: float) -> float | None:
    """``R_est``: the MEDIAN DEM along the ring, ``step`` apart (never a
    point sample at the anchor — OTHH Dewatering_01 read 0.80 against a
    rim of 0.71–2.96)."""
    from statistics import median
    ext = ring.exterior
    n = max(4, int(math.ceil(ext.length / step)))
    vals = []
    for i in range(n):
        p = ext.interpolate(ext.length * i / n)
        z = float(airport.dem.z(p.x, p.y))
        if not math.isnan(z):
            vals.append(z)
    return float(median(vals)) if vals else None


def _lonlat(airport: Airport, x: float, y: float) -> tuple[float, float]:
    """``(lon, lat)`` — the SIDECAR's own ordering (the published corridor
    is read back by ``verify`` against the patch's lat/lon, never the
    planar frame's metres)."""
    la, lo = airport.frame.transformers()[1](x, y)
    return (float(lo), float(la))


def _ll_pair(airport: Airport, geom) -> tuple[float, float]:
    _to_xy, to_ll = airport.frame.transformers()
    p = geom.representative_point() if geom.geom_type != "Point" else geom
    return to_ll(p.x, p.y)


def _ll(airport: Airport, geom) -> str:
    la, lo = _ll_pair(airport, geom)
    return f"{la:.6f},{lo:.6f}"


def object_decks(objects: _t.Sequence[obj8.PlacedObject]) -> list[tuple[str, Polygon, float]]:
    """``(object id, hard-deck footprint, rendered deck top)`` per
    hard-deck object — the tunnel pass's object bridges."""
    out = []
    for o in objects:
        if o.hard_deck is None or o.deck_top_z is None:
            continue
        for part in polygon_parts_with_area(o.hard_deck):
            out.append((o.id, part, float(o.deck_top_z)))
    return out
