"""THE PLACEMENT PLAN — data only (spec ``docs/specs/auto-patch-v2/
object-placement-spec.md`` §2; owner RULINGS 2026-09-11b).

X-Plane places an object's ORIGIN on the terrain under its placement
anchor.  The plan is therefore everything the two writers need and
nothing else:

* ``conversions`` (§3, §5) — the ``OBJECT_MSL`` / ``OBJECT_AGL``
  placements of PACK resources that become plain ``OBJECT`` ("on
  ground") rows in the DSF text.  Stock/library resources are never
  converted (09z (2): X-Plane places them exactly as authored).
* ``splits`` (§4, §6) — one authored placement replaced by N bodies,
  each a new ``.obj`` beside the original with its OWN anchor placed
  where the design surface equals that body's intended zero.
* ``kept`` — placements left exactly as authored, with the reason
  (stock resource, no genuine solid, a body that cannot be cut: §4.4).

``index`` is the placement's ORDINAL in the dump (0-based, dump order —
the identity ``airport/dsf.read_dump`` and ``airport/dsf_write`` both
count in), NOT the ``OBJECT_DEF`` index: def indices are shared by many
placements and are renumbered by nothing, so they identify no row.

The plan is written beside the patch as ``o4_v2_placement_<ICAO>.json``
(it replaces ``o4_v2_rebake_<ICAO>.json``).  JSON round-trips exactly.
No numpy, no shapely, no I/O here.
"""
from __future__ import annotations

import dataclasses as _dc
import json
import typing as _t

__all__ = [
    "PLAN_VERSION", "PLAN_FILENAME", "BACKUP_SUFFIX", "PROVENANCE_FILENAME",
    "CUT_MARK",
    "KIND_ON_GROUND", "KIND_MSL", "KIND_AGL", "CONVERTIBLE_KINDS",
    "BODY_CLASSES", "Provenance", "Conversion", "Anchor", "PlacementRef",
    "Body", "Split", "Kept", "PlacementPlan", "MslSeat", "Rider",
    "FacadeSeat",
    "AgpSeat",
    "POOL_QUANTA", "TOL_DEG",
]

#: 1: the first plan (11b — conversions, splits, kept).
#: 2 (#232): every body file this stage writes lost ``TILTED`` /
#: ``SLOPE_LIMIT`` (``obj8_split.SEAT_OWNED_DIRECTIVES``), so a plan
#: written by a v1 tree describes body files that are STILL TILTED in the
#: pack.  The bump refuses that plan, which is what makes the next build
#: re-cut and rewrite every body instead of re-applying a stale edit set
#: over files it did not write.
PLAN_VERSION = 2
#: ``<patch dir>/o4_v2_placement_<ICAO>.json``.
PLAN_FILENAME = "o4_v2_placement_{icao}.json"
#: The pristine DSF kept beside the written one (the OBJ discipline of
#: v1's ``object_rebake``: a rerun reads the BACKUP, never the
#: already-edited file, so the write is idempotent).
BACKUP_SUFFIX = ".anchor_bak"
#: Written beside the DSF by ``airport/dsf_write.write_pack``.
PROVENANCE_FILENAME = "o4_placement_provenance.json"
#: Every cut body file this writer makes carries it (``obj8_split``'s
#: provenance line); it is what says a file on a split's name is OURS to
#: replace or remove.  Lives here so both the write half
#: (``placement_write``) and the DSF writer (``dsf_write``) read ONE
#: definition without an import cycle.
CUT_MARK = "# o4 split of "

#: The DSF row keywords.  ``OBJECT`` is X-Plane's "on ground": no
#: elevation column, the origin sits on the terrain under the anchor.
KIND_ON_GROUND = "OBJECT"
KIND_MSL = "OBJECT_MSL"
KIND_AGL = "OBJECT_AGL"
#: What §5 converts (both carry an elevation column).
CONVERTIBLE_KINDS = (KIND_MSL, KIND_AGL)

#: ``Body.body_class`` (§2, §6).  Serialised under the JSON key
#: ``"class"`` — ``class`` is a Python keyword, so the field is not.
BODY_CLASSES = ("building", "skirted", "basin", "line_segment", "deck",
                "plate_only", "other")


def _f(x: _t.Any) -> float:
    return float(x)


@_dc.dataclass(frozen=True)
class Provenance:
    """What the write recorded about its input (§3.3): the sha256 of the
    dump text it edited, the engine version, the law digest of the
    configuration the plan was built under, and the counts."""

    dump_sha: str
    engine_version: str
    law_digest: str
    counts: _t.Mapping[str, int] = _dc.field(default_factory=dict)

    def to_dict(self) -> dict[str, _t.Any]:
        return {"dump_sha": self.dump_sha, "engine_version": self.engine_version,
                "law_digest": self.law_digest, "counts": dict(self.counts)}

    @classmethod
    def from_dict(cls, d: _t.Mapping[str, _t.Any]) -> "Provenance":
        return cls(str(d.get("dump_sha", "")), str(d.get("engine_version", "")),
                   str(d.get("law_digest", "")),
                   {str(k): int(v) for k, v in dict(d.get("counts", {})).items()})


#: ``MslSeat.why`` of a row LEFT OUT of the written DSF (#1914 A7, owner
#: 2026-11-06T16:13Z "hide cut shells": a concave cut shell whose surface the
#: terrain now is); ``dsf_write.edit_dump`` deletes it
HIDDEN = "hidden"


@_dc.dataclass(frozen=True)
class MslSeat:
    """§16g (5) (owner RULINGS 2026-09-13bw; owner 2026-09-11a/b "you can
    just change the elevation of each placement"): one placement seated
    by its DSF ROW — ``OBJECT_MSL lat lon heading elevation``.

    This is how a MULTI-ANCHOR resource is seated: one file placed at N
    anchors that need N different seats cannot carry a per-placement
    offset in the OBJ8, so the offset goes where it belongs, on the row.
    KCLT's passengers and seats (owner 13bj item 1) are 205 such
    placements the plan DROPS, and no family law reaches them."""

    index: int
    resource: str
    lon: float
    lat: float
    heading_deg: float
    #: the absolute MSL elevation written into the row
    elevation: float
    #: what chose it — ``unit`` (a footprint unit's plane) or ``surface``;
    #: :data:`HIDDEN` drops the row from the written DSF (#1914 A7)
    why: str = ""

    def to_dict(self) -> dict[str, _t.Any]:
        return {"index": self.index, "resource": self.resource,
                "lon": self.lon, "lat": self.lat,
                "heading": self.heading_deg,
                "elevation": self.elevation, "why": self.why}

    @classmethod
    def from_dict(cls, d: _t.Mapping[str, _t.Any]) -> "MslSeat":
        return cls(int(d["index"]), str(d["resource"]), _f(d["lon"]),
                   _f(d["lat"]), _f(d.get("heading", 0.0)),
                   _f(d.get("elevation", 0.0)), str(d.get("why", "")))


@_dc.dataclass(frozen=True)
class FacadeSeat:
    """#2042: one GRADED facade polygon pointed at a LOWERED copy of its
    ``.fac`` (``airport/facade_seat``).  ``index`` is the polygon's ORDINAL
    in the dump (every ``BEGIN_POLYGON``, dump order), ``resource`` its
    authored ``POLYGON_DEF``, ``new_resource`` the copy whose heights are
    moved by ``drop_m`` (negative); the anchor is the first wall's centre,
    where X-Plane reads the plane (``anchor_z``), and ``need_z`` the highest
    plane its base allows on the drawn ground."""

    index: int
    resource: str
    new_resource: str
    drop_m: float
    lon: float
    lat: float
    anchor_z: float
    need_z: float

    def to_dict(self) -> dict[str, _t.Any]:
        return {"index": self.index, "resource": self.resource,
                "new_resource": self.new_resource, "drop_m": self.drop_m,
                "lon": self.lon, "lat": self.lat, "anchor_z": self.anchor_z,
                "need_z": self.need_z}

    @classmethod
    def from_dict(cls, d: _t.Mapping[str, _t.Any]) -> "FacadeSeat":
        return cls(int(d["index"]), str(d["resource"]), str(d["new_resource"]),
                   _f(d["drop_m"]), _f(d.get("lon", 0.0)), _f(d.get("lat", 0.0)),
                   _f(d.get("anchor_z", 0.0)), _f(d.get("need_z", 0.0)))


@_dc.dataclass(frozen=True)
class AgpSeat:
    """#2090: one on-ground ``.agp`` row pointed at a LIFTED copy of its
    file (``airport/agp_ground``): every ``OBJ_DELTA`` height moved by
    ``lift_m`` so its connector floors meet the ``governor`` row's.
    ``index`` is the row's placement ordinal, ``resource`` its authored
    ``OBJECT_DEF``, ``new_resource`` the copy; ``(lon, lat)`` its
    ``GROUND_PT``, where X-Plane reads ``ground_z``, and ``need_z`` the
    datum the join asks for (the PUBLISHED group datum, spec 2090 A6).
    ``gp_relief_m`` (V4) is the drawn relief within 2 m of the ground point:
    a record only.  The row stays ON THE GROUND (Q-31)."""

    index: int
    resource: str
    new_resource: str
    lift_m: float
    governor: int
    lon: float
    lat: float
    ground_z: float
    need_z: float
    gp_relief_m: float = 0.0

    def to_dict(self) -> dict[str, _t.Any]:
        return {"index": self.index, "resource": self.resource,
                "new_resource": self.new_resource, "lift_m": self.lift_m,
                "governor": self.governor, "lon": self.lon, "lat": self.lat,
                "ground_z": self.ground_z, "need_z": self.need_z,
                "gp_relief_m": self.gp_relief_m}

    @classmethod
    def from_dict(cls, d: _t.Mapping[str, _t.Any]) -> "AgpSeat":
        return cls(int(d["index"]), str(d["resource"]), str(d["new_resource"]),
                   _f(d["lift_m"]), int(d.get("governor", -1)),
                   _f(d.get("lon", 0.0)), _f(d.get("lat", 0.0)),
                   _f(d.get("ground_z", 0.0)), _f(d.get("need_z", 0.0)),
                   _f(d.get("gp_relief_m", 0.0)))


@_dc.dataclass(frozen=True)
class Rider:
    """jetway-strip spec §4 (issue #31): a placement the plan holds NO
    geometry for (an ``.agp``, a dropped multi-anchor resource, a ``lib/``
    resource) that RIDES the unit whose outline it stands within
    ``reach_m`` of.  No body; a SEAT RECORD on its carrier.

    ``seat_z`` = the host unit's datum + the authored offset (the 11b
    conversion); ``seat_why``: ``on_ground`` (the terrain at the anchor
    IS the datum, or an ``.agp``, whose MSL row is unverified — §4 (3)),
    ``msl_written`` (a clamped gate: the row carries ``seat_z``) or
    ``no_host``.  ``terrain_z`` is the design surface at the anchor."""

    index: int
    resource: str
    lon: float
    lat: float
    heading_deg: float
    kind_before: str
    host_unit: str
    host_pid: str
    anchor_gap_m: float
    reach_m: float
    strip_id: str
    seat_z: float | None
    seat_why: str
    terrain_z: float | None = None

    def to_dict(self) -> dict[str, _t.Any]:
        return {"index": self.index, "resource": self.resource,
                "lon": self.lon, "lat": self.lat, "heading": self.heading_deg,
                "kind_before": self.kind_before, "host_unit": self.host_unit,
                "host_pid": self.host_pid, "anchor_gap_m": self.anchor_gap_m,
                "reach_m": self.reach_m, "strip_id": self.strip_id,
                "seat_z": self.seat_z, "seat_why": self.seat_why,
                "terrain_z": self.terrain_z}

    @classmethod
    def from_dict(cls, d: _t.Mapping[str, _t.Any]) -> "Rider":
        sz, tz = d.get("seat_z"), d.get("terrain_z")
        return cls(int(d["index"]), str(d["resource"]), _f(d["lon"]),
                   _f(d["lat"]), _f(d.get("heading", 0.0)),
                   str(d.get("kind_before", "OBJECT")),
                   str(d.get("host_unit", "")), str(d.get("host_pid", "")),
                   _f(d.get("anchor_gap_m", 0.0)), _f(d.get("reach_m", 0.0)),
                   str(d.get("strip_id", "")),
                   None if sz is None else _f(sz), str(d.get("seat_why", "")),
                   None if tz is None else _f(tz))


@_dc.dataclass(frozen=True)
class Conversion:
    """One placement that becomes an on-ground ``OBJECT`` row (§3.2a).
    ``z_before`` is the elevation column dropped: an absolute MSL height
    for ``OBJECT_MSL``, an AGL offset for ``OBJECT_AGL``."""

    index: int
    resource: str
    lon: float
    lat: float
    heading_deg: float
    kind_before: str
    z_before: float

    def to_dict(self) -> dict[str, _t.Any]:
        return {"index": self.index, "resource": self.resource, "lon": self.lon,
                "lat": self.lat, "heading": self.heading_deg,
                "kind_before": self.kind_before, "z_before": self.z_before}

    @classmethod
    def from_dict(cls, d: _t.Mapping[str, _t.Any]) -> "Conversion":
        return cls(int(d["index"]), str(d["resource"]), _f(d["lon"]), _f(d["lat"]),
                   _f(d.get("heading", 0.0)), str(d["kind_before"]),
                   _f(d.get("z_before", 0.0)))


@_dc.dataclass(frozen=True)
class Anchor:
    """A placed anchor: where X-Plane samples the terrain for the body
    (§6).  ``heading_deg`` is the placement heading (unchanged by the
    split: X-Plane rotates about the anchor)."""

    lon: float
    lat: float
    heading_deg: float

    def to_dict(self) -> dict[str, float]:
        return {"lon": self.lon, "lat": self.lat, "heading": self.heading_deg}

    @classmethod
    def from_dict(cls, d: _t.Mapping[str, _t.Any]) -> "Anchor":
        return cls(_f(d["lon"]), _f(d["lat"]), _f(d.get("heading", 0.0)))


@_dc.dataclass(frozen=True)
class PlacementRef:
    """The ORIGINAL placement a split replaces."""

    index: int
    resource: str
    lon: float
    lat: float
    heading_deg: float

    def to_dict(self) -> dict[str, _t.Any]:
        return {"index": self.index, "resource": self.resource, "lon": self.lon,
                "lat": self.lat, "heading": self.heading_deg}

    @classmethod
    def from_dict(cls, d: _t.Mapping[str, _t.Any]) -> "PlacementRef":
        return cls(int(d["index"]), str(d["resource"]), _f(d["lon"]), _f(d["lat"]),
                   _f(d.get("heading", 0.0)))


@_dc.dataclass(frozen=True)
class Body:
    """One rigid body cut out of an authored file (§4).  ``components``
    are indices into ``auto_patch_v2.airport.obj8.solid_components`` of
    the AUTHORED file; ``authored_offset`` is the rigid translation
    ``(dx, dy, dz)`` applied to its vertices in the authored frame so
    that the body's foot lands on the terrain at ``anchor`` (§4.3, §6).
    ``new_resource`` is pack-relative, as an ``OBJECT_DEF`` spells it."""

    body_id: str
    body_class: str
    components: tuple[int, ...]
    anchor: Anchor
    anchor_reason: str
    new_resource: str
    authored_offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
    #: §13: how many ELEVATED bodies this file CARRIES at their authored
    #: offset (a roof, a deck, a tower part — they keep their height
    #: relative to the carrier and never take an anchor of their own)
    elevated_members: int = 0
    #: §14 (1): this whole file is FOOTLESS — it stands on no ground
    #: contact and rides its carrier's anchor and zero
    elevated: bool = False
    #: §14 (1): the CARRIER's file, when this one is carried ("" if not).
    #: The §14 (4) census reads it: a footless body with no carrier is
    #: either at the datum or on the ground, and both bars are 0.
    merged_into: str = ""
    #: the design surface under the anchor (``None`` outside every graded
    #: face) and the body's intended zero in its authored frame — the two
    #: numbers the §14 (4) SPREAD reads (``surface_z - y_zero`` is the
    #: file's zero plane in world height)
    surface_z: float | None = None
    y_zero: float = 0.0
    #: §15 (3): the body's PLAN box ``(lat0, lon0, lat1, lon1)`` and how
    #: many GROUND-CONTACT FEET it holds.  The stands-over census reads
    #: both: which footed body of another placement lies under this one's
    #: footprint, and whether this one is footed at all.  A foot census
    #: cannot see the class — a carried body has no feet, and a body on
    #: its own low-side foot reads every foot of its own as lawful.
    plan_box: tuple[float, float, float, float] | None = None
    feet: int = 0
    #: §16 (2): the body's OWN GEOMETRY box — the hull of every part it
    #: holds, elevated parts included, where ``plan_box`` is the GROUND
    #: footprint the stands-over relation reads.  The §16 census reads
    #: ``float = zero - ground_under_geometry`` here: the ground under a
    #: carried roof is the roof's own ground, never its carrier's box.
    geom_box: tuple[float, float, float, float] | None = None
    #: §16 (3): the body's FOOTPRINT boxes (its largest part boxes, at
    #: most :data:`FOOT_BOXES_MAX`) — the geometry the stands-over
    #: relation is measured on by BOTH the carrier search and the census,
    #: because a body's hull box is a crude proxy for its footprint (a
    #: fence segment's box contains a garage roof its footprint never
    #: touches).  Bounded because a plan carrying every part box of every
    #: body doubles its own size.
    foot_boxes: tuple[tuple[float, float, float, float], ...] = ()
    #: §16 (3): the body's FOOTPRINT FILL — whether it is a SOLID that may
    #: carry another body's zero (and therefore, for the census, whether
    #: it is a body another body can be said to STAND OVER at all)
    fill: float = 1.0
    #: §16a (2): how far this body's own zero stands from the ground
    #: under its OWN feet — the law's carrier test, published so the
    #: census asks it too before calling this body "the body beneath".
    #: ``None`` off-sheet, and for a body that is itself carried.
    ground_off: float | None = None
    #: §16b (4): THE WRITTEN GEOMETRY, sampled — ``(lat, lon, lowest y)``
    #: per cell of the body's own triangles.  Every §16 / §16a number is
    #: read here and never on ``geom_box``: a carried body's box is its
    #: CARRIER's patch, which is why every bar read 0 while the eye read
    #: +16 m over the ground (11ap).
    geom_pts: tuple[tuple[float, float, float], ...] = ()
    #: §16e: this body is anchored on a DATUM — a crest plate or a deck
    #: top, an authored height the law puts AT the ground.  Published
    #: because its ``y_zero`` is +5 … +10 m BY CONSTRUCTION and every
    #: reader that judges a high ``y_zero`` (§13's "elevated bodies as
    #: own files", bar 0) would otherwise count the law as its defect.
    datum: bool = False
    #: §16e (3): THE BRIDGE THIS BODY BELONGS TO — the DECK resource
    #: whose model footprint polygon contains its plan centroid (or comes
    #: within 0.5 m of it), else ``""``.  Published because nothing else
    #: in either plan names a bridge (``airport/bridge_family``): the ROW
    #: puts three of OTHH's on one AGL and the deck's RING is a bbox.
    bridge_of: str = ""
    #: §16f (1): THE FAMILY THIS BODY'S ZERO PLANE BELONGS TO — the
    #: connected plan cluster of one shared-datum unit whose members take
    #: one zero (``airport/placement_family``), else ``""``.  A carried
    #: body takes its carrier's anchor and so publishes its family.
    family_of: str = ""
    #: §16g (1) (owner RULINGS 2026-09-13bo): the FOOTPRINT UNIT
    unit_of: str = ""
    #: §16g (6) (owner RULINGS 2026-09-13cn): ``"<unit a>|<unit b>"`` where
    #: this body CONNECTS two footprint units (an empty side is open
    #: ground).  It is seated on its HIGH end's unit datum until §10's
    #: station cut is written for it; the pair is published because the
    #: census has to be able to name the two units the piece must reach.
    connector_of: str = ""
    #: owner RULINGS 2026-10-14g (1): the authored ``OBJECT_AGL`` lift this
    #: body's row KEEPS (written ``OBJECT_AGL``), 0 for an on-ground row
    lift_m: float = 0.0
    #: #1903: the ``OBJECT_MSL`` elevation this body's row is WRITTEN at, or
    #: ``None`` for an on-ground row.  A body whose own anchor falls off the
    #: DSF's tile is anchored on it and keeps its seat by its row
    #: (``split_guard.on_tile``): no mesh under the new anchor is its ground.
    msl_z: float | None = None
    #: §9a (#2063 round 3): the ISOLATED share this body is written in
    #: (``isolated_seat``: its lowest contact feet, one frame), else ``""``
    isolated_of: str = ""
    #: stage 5 (V5, RULINGS 2026-12-02a): the ``OBJECT_AGL`` elevation this
    #: body's row is WRITTEN at -- its file keeps the pristine y and the
    #: row seats it at its group's one DSF point -- or ``None`` (the row as
    #: before: on-ground, the authored lift, or ``msl_z``)
    row_agl: float | None = None

    def to_dict(self) -> dict[str, _t.Any]:
        d = self._dict()
        if self.lift_m:
            d["lift_m"] = self.lift_m
        if self.msl_z is not None:
            d["msl_z"] = self.msl_z
        if self.isolated_of:
            d["isolated_of"] = self.isolated_of
        if self.row_agl is not None:
            d["row_agl"] = self.row_agl
        return d

    def _dict(self) -> dict[str, _t.Any]:
        return {"body_id": self.body_id, "class": self.body_class,
                "components": list(self.components), "anchor": self.anchor.to_dict(),
                "anchor_reason": self.anchor_reason, "new_resource": self.new_resource,
                "authored_offset": list(self.authored_offset),
                "elevated_members": self.elevated_members,
                "elevated": self.elevated, "merged_into": self.merged_into or None,
                "surface_z": self.surface_z, "y_zero": self.y_zero,
                "plan_box": None if self.plan_box is None else list(self.plan_box),
                "feet": self.feet,
                "geom_box": None if self.geom_box is None else list(self.geom_box),
                "foot_boxes": [list(b) for b in self.foot_boxes],
                "fill": self.fill, "ground_off": self.ground_off,
                "datum": self.datum, "bridge_of": self.bridge_of or None,
                "family_of": self.family_of or None,
                "unit_of": self.unit_of or None,
                "connector_of": self.connector_of or None,
                "geom_pts": [[round(q[0], 8), round(q[1], 8), round(q[2], 3)]
                             for q in self.geom_pts]}

    @classmethod
    def from_dict(cls, d: _t.Mapping[str, _t.Any]) -> "Body":
        off = d.get("authored_offset", (0.0, 0.0, 0.0))
        sz = d.get("surface_z")
        return cls(str(d["body_id"]), str(d.get("class", "other")),
                   tuple(int(c) for c in d.get("components", ())),
                   Anchor.from_dict(d["anchor"]), str(d.get("anchor_reason", "")),
                   str(d["new_resource"]),
                   (_f(off[0]), _f(off[1]), _f(off[2])),
                   int(d.get("elevated_members", 0)),
                   bool(d.get("elevated", False)),
                   str(d.get("merged_into") or ""),
                   None if sz is None else _f(sz), _f(d.get("y_zero", 0.0)),
                   None if d.get("plan_box") is None
                   else tuple(_f(q) for q in d["plan_box"]),
                   int(d.get("feet", 0)),
                   None if d.get("geom_box") is None
                   else tuple(_f(q) for q in d["geom_box"]),
                   tuple(tuple(_f(q) for q in b)
                         for b in d.get("foot_boxes", ())),
                   _f(d.get("fill", 1.0)),
                   None if d.get("ground_off") is None
                   else _f(d["ground_off"]),
                   tuple((_f(q[0]), _f(q[1]), _f(q[2]))
                         for q in d.get("geom_pts", ()) or ()),
                   bool(d.get("datum", False)),
                   str(d.get("bridge_of") or ""),
                   str(d.get("family_of") or ""),
                   str(d.get("unit_of") or ""),
                   str(d.get("connector_of") or ""),
                   _f(d.get("lift_m", 0.0)),
                   None if d.get("msl_z") is None else _f(d["msl_z"]),
                   str(d.get("isolated_of") or ""),
                   None if d.get("row_agl") is None else _f(d["row_agl"]))


@_dc.dataclass(frozen=True)
class Split:
    """One authored placement replaced by its bodies' placements."""

    placement: PlacementRef
    bodies: tuple[Body, ...]

    def to_dict(self) -> dict[str, _t.Any]:
        return {"placement": self.placement.to_dict(),
                "bodies": [b.to_dict() for b in self.bodies]}

    @classmethod
    def from_dict(cls, d: _t.Mapping[str, _t.Any]) -> "Split":
        return cls(PlacementRef.from_dict(d["placement"]),
                   tuple(Body.from_dict(b) for b in d.get("bodies", ())))


@_dc.dataclass(frozen=True)
class Kept:
    """A placement left exactly as authored, and why."""

    index: int
    resource: str
    reason: str
    #: owner RULINGS 2026-11-09a (15): the structure units its bodies were
    #: seated in (the patch editor's object group joins it by them, #1970),
    #: its anchor and the zero its authored row lands at (m MSL) — where a
    #: group offset moves it from, as one whole
    units: tuple[str, ...] = ()
    lat: float | None = None
    lon: float | None = None
    zero_m: float | None = None

    def to_dict(self) -> dict[str, _t.Any]:
        d: dict[str, _t.Any] = {"index": self.index, "resource": self.resource,
                                "reason": self.reason}
        if self.units:
            d.update(units=list(self.units), lat=self.lat, lon=self.lon,
                     zero_m=self.zero_m)
        return d

    @classmethod
    def from_dict(cls, d: _t.Mapping[str, _t.Any]) -> "Kept":
        def opt(k: str) -> float | None:
            return None if d.get(k) is None else _f(d[k])
        return cls(int(d["index"]), str(d["resource"]), str(d.get("reason", "")),
                   tuple(str(u) for u in d.get("units") or ()),
                   opt("lat"), opt("lon"), opt("zero_m"))


@_dc.dataclass(frozen=True)
class PlacementPlan:
    """The whole plan for ONE pack DSF.  ``dsf_path`` and
    ``dsf_backup_path`` are absolute; ``pack_root`` is the pack folder
    the two are under (parameterised so a lane writes a COPY — §3.5: a
    lane NEVER writes the real X-Plane install)."""

    icao: str
    pack_name: str
    pack_root: str
    dsf_path: str
    dsf_backup_path: str
    provenance: Provenance
    conversions: tuple[Conversion, ...] = ()
    #: §16g (5): the placements seated by their DSF row (``MslSeat``)
    msl_seats: tuple[MslSeat, ...] = ()
    splits: tuple[Split, ...] = ()
    kept: tuple[Kept, ...] = ()
    #: jetway-strip spec §4 (2) / C18 (issue #31): the riders' seat
    #: records and the strips the design surface levelled (the published
    #: ``jetway_strips`` records, carried verbatim)
    riders: tuple[Rider, ...] = ()
    jetway_strips: tuple[_t.Mapping[str, _t.Any], ...] = ()
    #: #2042: graded facade polygons pointed at a lowered copy of their file
    facade_seats: tuple[FacadeSeat, ...] = ()
    #: #2090: on-ground .agp rows pointed at a lifted copy of their file
    agp_seats: tuple[AgpSeat, ...] = ()
    #: #1884: GUEST BODIES — splits of a placement written in ANOTHER
    #: tile's DSF whose bodies stand on THIS DSF's tile
    #: (``airport/tile_route``).  The placement is no row of this dump:
    #: its bodies are APPENDED as new rows, and it claims no ordinal.
    guests: tuple[Split, ...] = ()
    #: #2129: a GUEST plan's ground mark — what its bodies were seated on
    #: (``tile_route.neighbour_ground``); kept in its pack-record row, never
    #: in the plan JSON
    ground: str = ""

    # ── views the writers use ───────────────────────────────────────────
    def conversion_indices(self) -> frozenset[int]:
        return frozenset(c.index for c in self.conversions)

    def split_indices(self) -> frozenset[int]:
        return frozenset(s.placement.index for s in self.splits)

    def new_resources(self) -> tuple[str, ...]:
        """Every ``new_resource`` a split needs an ``OBJECT_DEF`` for, in
        first-appearance order and de-duplicated (two bodies may share a
        resource only by construction error, but the def list must not
        gain it twice)."""
        seen: dict[str, None] = {}
        for s in self.splits + self.guests:
            for b in s.bodies:
                seen.setdefault(b.new_resource, None)
        return tuple(seen)

    def new_facades(self) -> tuple[str, ...]:
        """Every lowered facade copy a ``POLYGON_DEF`` is appended for, in
        first-appearance order, de-duplicated (#2042)."""
        return tuple(dict.fromkeys(f.new_resource for f in self.facade_seats))

    def new_agps(self) -> tuple[str, ...]:
        """Every lifted ``.agp`` copy an ``OBJECT_DEF`` is appended for, in
        first-appearance order, de-duplicated (#2090)."""
        return tuple(dict.fromkeys(a.new_resource for a in self.agp_seats))

    def counts(self) -> dict[str, int]:
        per_kind: dict[str, int] = {}
        for c in self.conversions:
            per_kind[c.kind_before] = per_kind.get(c.kind_before, 0) + 1
        return {"conversions": len(self.conversions),
                "conversions_msl": per_kind.get(KIND_MSL, 0),
                "conversions_agl": per_kind.get(KIND_AGL, 0),
                "splits": len(self.splits),
                "bodies": sum(len(s.bodies) for s in self.splits),
                "new_resources": len(self.new_resources()),
                "kept": len(self.kept),
                # §16g (5): placements seated by their DSF row
                "msl_seats": len(self.msl_seats),
                "facade_seats": len(self.facade_seats),
                **({"agp_seats": len(self.agp_seats)} if self.agp_seats else {}),
                # #1884: bodies of another tile's placements written here
                "guest_bodies": sum(len(s.bodies) for s in self.guests)}

    # ── the shared DSF (#25) ────────────────────────────────────────────
    def claimed_indices(self) -> frozenset[int]:
        """Every placement ordinal this plan edits: converted, row-seated
        or split.  What ``compose`` lets this plan WIN over a sibling's."""
        return (self.conversion_indices() | self.split_indices()
                | frozenset(m.index for m in self.msl_seats))

    def edit_rows(self) -> dict[str, _t.Any]:
        """The COMPACT edit set — exactly what ``dsf_write.edit_dump``
        reads and nothing else: the conversions, the row seats and, per
        split, the placement plus each body's ``new_resource`` and
        anchor.  Round-trips through ``from_dict`` (the body fields that
        do not shape a DSF row take their defaults).  This is what the
        pack record keeps per airport so a SIBLING airport's edits can be
        re-applied when another airport writes the same DSF."""
        return {"version": PLAN_VERSION, "icao": self.icao,
                "conversions": [c.to_dict() for c in self.conversions],
                "msl_seats": [m.to_dict() for m in self.msl_seats],
                "facade_seats": [f.to_dict() for f in self.facade_seats],
                **({"agp_seats": [a.to_dict() for a in self.agp_seats]}
                   if self.agp_seats else {}),
                "splits": [_edit_split(s) for s in self.splits],
                # #1884: appended rows, re-applied with the sibling's edits
                **({"guests": [_edit_split(s) for s in self.guests]}
                   if self.guests else {})}

    def compose(self, others: _t.Iterable["PlacementPlan"]) -> "PlacementPlan":
        """THIS plan plus every sibling's edits for the SAME DSF (#25:
        TNCM + TFFG are served by one pack DSF, and a write that carried
        only its own airport's plan erased the other's rows and orphaned
        its body files).

        This plan wins every ordinal it claims; among the siblings the
        first one given wins (callers pass them in a fixed order).  The
        result carries this plan's identity, provenance and ``kept``
        list — it is the DSF edit, not a new plan of record."""
        conv = list(self.conversions)
        msl = list(self.msl_seats)
        spl = list(self.splits)
        taken = set(self.claimed_indices())
        for o in others:
            for c in o.conversions:
                if c.index not in taken:
                    conv.append(c)
                    taken.add(c.index)
            for m in o.msl_seats:
                if m.index not in taken:
                    msl.append(m)
                    taken.add(m.index)
            for s in o.splits:
                if s.placement.index not in taken:
                    spl.append(s)
                    taken.add(s.placement.index)
        fac = list(self.facade_seats)
        polys = {f.index for f in fac}
        for o in others:                    # #2042: polygon ordinals
            for f in o.facade_seats:
                if f.index not in polys:
                    fac.append(f)
                    polys.add(f.index)
        agps = list(self.agp_seats)         # #2090: row ordinals
        taken_a = {a.index for a in agps}
        for o in others:
            for a in getattr(o, "agp_seats", ()):
                if a.index not in taken_a:
                    agps.append(a)
                    taken_a.add(a.index)
        # #1884: guest bodies claim no ordinal — every plan's are written
        guests = self.guests + tuple(g for o in others for g in o.guests)
        return _dc.replace(self, conversions=tuple(conv), msl_seats=tuple(msl),
                           splits=tuple(spl), facade_seats=tuple(fac),
                           agp_seats=tuple(agps),
                           guests=guests)

    # ── JSON ────────────────────────────────────────────────────────────
    def to_dict(self) -> dict[str, _t.Any]:
        return {"version": PLAN_VERSION, "icao": self.icao,
                "pack_name": self.pack_name, "pack_root": self.pack_root,
                "dsf_path": self.dsf_path, "dsf_backup_path": self.dsf_backup_path,
                "provenance": self.provenance.to_dict(),
                "counts": self.counts(),
                "conversions": [c.to_dict() for c in self.conversions],
                "splits": [s.to_dict() for s in self.splits],
                "kept": [k.to_dict() for k in self.kept],
                "msl_seats": [m.to_dict() for m in self.msl_seats],
                "facade_seats": [f.to_dict() for f in self.facade_seats],
                **({"agp_seats": [a.to_dict() for a in self.agp_seats]}
                   if self.agp_seats else {}),
                "riders": [r.to_dict() for r in self.riders],
                "jetway_strips": [dict(j) for j in self.jetway_strips],
                **({"guests": [s.to_dict() for s in self.guests]}
                   if self.guests else {})}

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))

    @classmethod
    def from_dict(cls, d: _t.Mapping[str, _t.Any]) -> "PlacementPlan":
        if d.get("version") != PLAN_VERSION:
            raise ValueError(f"placement plan version {d.get('version')!r} "
                             f"!= {PLAN_VERSION}")
        return cls(icao=str(d["icao"]), pack_name=str(d.get("pack_name", "")),
                   pack_root=str(d.get("pack_root", "")),
                   dsf_path=str(d.get("dsf_path", "")),
                   dsf_backup_path=str(d.get("dsf_backup_path", "")),
                   provenance=Provenance.from_dict(d.get("provenance", {})),
                   conversions=tuple(Conversion.from_dict(c)
                                     for c in d.get("conversions", ())),
                   splits=tuple(Split.from_dict(s) for s in d.get("splits", ())),
                   kept=tuple(Kept.from_dict(k) for k in d.get("kept", ())),
                   msl_seats=tuple(MslSeat.from_dict(m)
                                   for m in d.get("msl_seats", ())),
                   facade_seats=tuple(FacadeSeat.from_dict(f)
                                      for f in d.get("facade_seats", ())),
                   agp_seats=tuple(AgpSeat.from_dict(a)
                                   for a in d.get("agp_seats", ())),
                   riders=tuple(Rider.from_dict(r) for r in d.get("riders", ())),
                   jetway_strips=tuple(dict(j) for j in d.get("jetway_strips", ())),
                   guests=tuple(Split.from_dict(s) for s in d.get("guests", ())))

    @classmethod
    def from_json(cls, text: str) -> "PlacementPlan":
        return cls.from_dict(json.loads(text))


def _edit_split(s: Split) -> dict[str, _t.Any]:
    """One split as :meth:`PlacementPlan.edit_rows` keeps it: the placement
    and each body's ``new_resource``, anchor and row seat."""
    return {"placement": s.placement.to_dict(),
            "bodies": [{"body_id": b.body_id,
                        "class": b.body_class,
                        "new_resource": b.new_resource,
                        "anchor": b.anchor.to_dict(),
                        # 14g (1): the row's kept lift
                        **({"lift_m": b.lift_m} if b.lift_m else {}),
                        # #1903: the row's MSL seat
                        **({"msl_z": b.msl_z} if b.msl_z is not None else {})}
                       for b in s.bodies]}


#: THE DSF COORDINATE QUANTUM (``airport/dsf_write``'s own measurement,
#: KMCI 2026-09-11): a pool plane stores ``offset + span * q / 65535``
#: for a 16-bit ``q``, so a written coordinate drifts up to ``span /
#: POOL_QUANTA`` from the plan's (4.77e-07 deg on a 0.03125 deg pool,
#: ~0.05 m).  ``TOL_DEG`` is the writer's pinned round-trip tolerance,
#: ~4 quanta of that pool.  Defined HERE so a law that must stand clear
#: of the requantisation (the basin rim anchor, issue #527) reads the
#: writer's own number without importing the writer.
POOL_QUANTA = 65535.0
TOL_DEG = 2.0e-6
