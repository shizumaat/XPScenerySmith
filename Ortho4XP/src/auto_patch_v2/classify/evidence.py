"""Classification EVIDENCE — the geometry the scorer reads (plan §1 row
2: apt.dat surface + taxi network + OSM/DSF footprints).

Everything here is derived once from the :class:`Airport`; the scorer
(``roles.py``) never touches a source record.  shapely lives in this
package and ``planar/`` only.
"""
from __future__ import annotations

import dataclasses as _dc
import math
import re
import typing as _t

import shapely
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.ops import unary_union
from shapely.strtree import STRtree

from ..geom.slope_pad import slope_witness
from ..geom.route_over_pad import OVER, RouteWitness
from ..geom import (cluster_building_evidence, cluster_outlines,
                    osm_building_evidence, pad_shade_extra)
from ..airport.slab_faces import witness_faces
from ..geom.base_slab import pad_shades, slab_polygons
from ..law.tables import base_slab_law, pad_admission
from ..model.airport import Airport, Runway
from ..model.frame import XY
from .rules import Rules
from .wall_clip import clip_at_walls, cutting_walls
from ..geom.parts import line_parts
from ..geom.valid_area import valid_area

__all__ = ["Chain", "Evidence", "build_evidence", "polygon_from",
           "polygon_parts", "chains_from_edges", "apron_named", "is_library_path",
           "taxi_name_match", "parking_polys"]

_LETTERS = "ABCDEF"


@_dc.dataclass
class Chain:
    """A maximal connectivity route of network edges (user 2026-06-29:
    grouped by CONNECTIVITY, never by name): ``letters`` per segment,
    ``runway_contact`` per end (the chain ended at a runway node)."""

    id: int
    line: LineString
    letters: tuple[str | None, ...]
    names: frozenset[str]
    runway_contact: tuple[bool, bool]
    service: bool
    end_degree: tuple[int, int] = (0, 0)
    #: An end node lies in the taxi-network component that reaches a
    #: runway (owner 2026-09-04j item 4: pavement a network taxiway runs
    #: onto is airside even when no pavement touch-chain reaches it).
    runway_network: bool = False
    #: An OSM ``service=parking_aisle`` way: LOT evidence, never a road
    #: a strip is read from (owner 2026-09-04j).
    aisle: bool = False

    @property
    def letter(self) -> str | None:
        """The widest class the chain carries."""
        ls = [l for l in self.letters if l]
        return max(ls, key=_LETTERS.find) if ls else None


@_dc.dataclass
class Evidence:
    """The scorer's inputs."""

    runway_polys: list[tuple[Runway, Polygon]]
    runway_union: Polygon | MultiPolygon
    pavement_polys: list[tuple[str, Polygon]]
    pavement_union: Polygon | MultiPolygon
    taxi_chains: list[Chain]
    truck_chains: list[Chain]
    pads: list[tuple[str, Polygon]]
    pad_union: Polygon | MultiPolygon
    boundary: Polygon | MultiPolygon | None
    terminal_present: bool
    dropped_pads: int
    leadin_chains: list[Chain]
    dsf_pavements_kept: int
    dsf_pavements_dropped: int
    #: OSM ``highway=*`` road centrelines on pavement, deduped against the
    #: 1206 routes (owner 2026-09-04j evidence; ``rules.osm_roads``).
    road_chains: list[Chain] = _dc.field(default_factory=list)
    #: OSM ``amenity=parking`` polygons (``rules.lot.parking_cover_fraction``),
    #: :func:`parking_polys` over the ``parking`` feed (#1854).
    parking_polys: list[tuple[str, Polygon]] = _dc.field(default_factory=list)
    #: THE SKIRTED PADS NEVER MINTED (owner RULINGS 2026-09-10ag, spec
    #: §22.2): one line per candidate pad dropped because skirted
    #: placements cover it and the relief is inside their skirt — the
    #: pad's would-be ref, its area, relief and the skirt depth ``s``.
    skirted_pads: list[str] = _dc.field(default_factory=list)
    #: the taxi chains per letter source (``classify/taxi_letter``):
    #: ``1202`` / ``width`` / ``default``
    taxi_letter_sources: dict[str, int] = _dc.field(default_factory=dict)
    #: MAIN'S PAD SET (master 2026-10-20 on owner RULINGS 2026-10-19w):
    #: the pads minted with the slope witness disarmed — the set stage 1's
    #: map carries (``pipeline/stage_one_map.base_pad_map``), so the 19w
    #: pads, their reshaped outlines, the door lines and the blend are all
    #: stage 2's.  ``None`` where the witness changed no pad.
    base_pads: list[tuple[str, Polygon]] | None = None
    #: THE JETWAY GROUND (issue #802): the PAVEMENT a terminal pad took in
    #: when it grew over its jetways (owner RULINGS 2026-10-16b (1),
    #: :func:`_with_jetways`) — the ground stays pavement-senior for the
    #: pad's relief target (``constraints/pad_relief``).
    jetway_ground: list[Polygon] = _dc.field(default_factory=list)
    #: THE WALL CLIP (#1158, ``classify/wall_clip``): its stats
    wall_clip: dict = _dc.field(default_factory=dict)
    #: THE REFUSED GROUND (lane ``lk1fix``, owner RULINGS 2026-11-19k (2)
    #: with 19m (3)): every candidate footprint the route rule refused — a
    #: 1202 route passes over it, so it is no building and mints no pad —
    #: stays OUT of the gap mint, which would otherwise read the freed ground
    #: as new APRON (``classify/gap_mint``): a refusal is a groundside
    #: decision and never grows the airside (RULINGS 2026-07-30, airside is
    #: king; MEASURED LGAV: the freed ring became 31,152 m2 of ``gapapron``
    #: and moved 123 certified apron nodes up to 0.15 m).
    refused_ground: list[Polygon] = _dc.field(default_factory=list)


# ── names (the author's own word for a page) ────────────────────────────

def apron_named(description: str, rules: Rules) -> bool:
    """The apt.dat 110 description names an APRON (``lot.apron_name_tokens``)."""
    d = description.lower()
    return any(t in d for t in rules.lot.apron_name_tokens)


def is_library_path(description: str) -> bool:
    """The description is a pack LIBRARY PATH (a DSF ``.pol`` page's or a
    draped object's name), not an author's apt.dat 110 description.  Its
    words weigh least (owner Q5 2026-11-17T14:38Z: "would have little
    weight, but in the absence of other evidence could be useful")."""
    d = description.strip().lower()
    return "/" in d or "\\" in d or d.endswith((".pol", ".obj", ".agp", ".fac"))


def taxi_name_match(description: str, rules: Rules) -> tuple[str, str] | None:
    """THE TAXI-NAME RULE (RULINGS 2026-09-04z(1), ``rules.taxi_name``):
    ``(token, designator)`` when the apt.dat 110 description names a
    taxiway — a whole-word ``tokens`` match ("Taxiway B", "TWY A1") — else
    ``None``.  Names nothing when: the description also names an APRON
    (the apron name is senior — a "Taxiway E apron" is the apron a
    taxiway crosses, RULINGS 2026-09-03j); or it is one of the editor's
    ``unauthored_names`` plus an optional number ("New Taxiway 41" is
    WED's default for every new pavement — CYXY's roads and lots all
    carry it).  The designator is the word after the token when it is
    at most ``designator_max_len`` characters, else empty."""
    tn = rules.taxi_name
    # a library path's separators are word breaks (#2134: ``_`` is a word
    # character, so ``\btaxiway\b`` never matched ``KBNA_Taxiway-TJL.pol``)
    d = " ".join(re.sub(r"[_/\\.]+", " ", description.lower()).split())
    if not d or apron_named(d, rules):
        return None
    for u in tn.unauthored_names:
        if re.fullmatch(re.escape(u.lower()) + r"\s*\d*", d):
            return None
    for tok in tn.tokens:
        m = re.search(r"\b" + re.escape(tok.lower()) + r"\b[\s:\-]*([a-z0-9]*)", d)
        if m is None:
            continue
        desig = m.group(1)
        if len(desig) > tn.designator_max_len:
            desig = ""
        return tok, desig.upper()
    return None


# ── polygons ─────────────────────────────────────────────────────────────

def polygon_from(outer: _t.Sequence[XY], holes: _t.Sequence[_t.Sequence[XY]] = ()
                 ) -> Polygon | None:
    """A VALID polygon from rings (``buffer(0)`` repair; the largest part
    of a self-intersecting source — v1 ``_parse_pavement``).

    ``buffer(0)`` itself can hand back an INVALID polygon: MEASURED #2298
    (LEMO), a 5-vertex footprint-cache ring folded flat onto itself (0.035
    m2, two corners 1e-11 m apart) came back unchanged as a shell with a
    hole outside it, and the fallback pads' ``unary_union`` aborted on the
    zero-length edge.  What ``buffer(0)`` leaves invalid is read by its
    valid area (``geom.valid_area``) — every ring ``buffer(0)`` already
    repairs is read as before."""
    if len(outer) < 3:
        return None
    try:
        p = Polygon(outer, [h for h in holes if len(h) >= 3])
    except (ValueError, TypeError):
        return None
    if not p.is_valid:
        p = p.buffer(0)
        if not p.is_valid:
            p = valid_area(p)
    if p.is_empty:
        return None
    if p.geom_type != "Polygon":
        parts = [g for g in getattr(p, "geoms", ()) if g.geom_type == "Polygon"]
        if not parts:
            return None
        p = max(parts, key=lambda g: g.area)
    return p


def polygon_parts(geom) -> list[Polygon]:
    """The Polygon parts of any geometry (empty -> []), in order — a
    collection's members read through, so a MultiPolygon inside a
    GeometryCollection keeps its polygons.  MEASURED (OTHH, #1103): a
    snap-grid ``set_precision`` returned a GeometryCollection holding the
    gap sheet's MultiPolygon and a sliver line, and the flat read dropped
    a 47,147 m2 gap piece and a 4,187 m2 gap apron whole."""
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "Polygon":
        return [geom]
    return [p for g in getattr(geom, "geoms", ()) for p in polygon_parts(g)]


def runway_rectangle(rw: Runway) -> Polygon:
    """The runway slab: physical end to physical end (the apt.dat ends
    plus each end's blast pad / overrun), full width (v1 trims 3 m each
    side — a legacy margin v2 does not carry).  The corners are the
    model's own (``Runway.slab_corners``): ONE derivation, shared with
    the strip footprint (§40 (1))."""
    return Polygon(rw.slab_corners)


# ── network chains ───────────────────────────────────────────────────────

def chains_from_edges(nodes: _t.Mapping[int, XY],
                      edges: _t.Sequence[tuple[int, int, str | None, str]],
                      split_nodes: _t.Collection[int], service: bool,
                      first_id: int = 0) -> list[Chain]:
    """Maximal chains through degree-2 nodes; ``edges`` are
    ``(a, b, letter, name)``; a chain also splits at ``split_nodes``
    (runway contacts, network junctions)."""
    adj: dict[int, list[int]] = {}
    for i, (a, b, _l, _n) in enumerate(edges):
        adj.setdefault(a, []).append(i)
        adj.setdefault(b, []).append(i)
    breaks = {n for n, es in adj.items() if len(es) != 2} | set(split_nodes)
    used = [False] * len(edges)
    out: list[Chain] = []

    def walk(start: int, ei: int) -> None:
        nid = start
        seq: list[int] = []
        while True:
            used[ei] = True
            seq.append(ei)
            a, b, _l, _n = edges[ei]
            nid = b if a == nid else a
            if nid in breaks:
                break
            nxt = [e for e in adj[nid] if not used[e]]
            if not nxt:
                break
            ei = nxt[0]
        _emit(seq, start, nid)

    def _emit(seq: list[int], start: int, end: int) -> None:
        pts = [nodes[start]]
        nid = start
        letters: list[str | None] = []
        names: set[str] = set()
        for ei in seq:
            a, b, letter, name = edges[ei]
            nid = b if a == nid else a
            pts.append(nodes[nid])
            letters.append(letter)
            if name:
                names.add(name)
        pts = [p for i, p in enumerate(pts) if i == 0 or p != pts[i - 1]]
        if len(pts) < 2:
            return
        out.append(Chain(first_id + len(out), LineString(pts), tuple(letters),
                         frozenset(names),
                         (start in split_nodes, end in split_nodes), service,
                         (len(adj.get(start, ())), len(adj.get(end, ())))))

    for n in sorted(breaks):
        for ei in adj.get(n, []):
            if not used[ei]:
                walk(n, ei)
    for i in range(len(edges)):          # pure cycles (no break node)
        if not used[i]:
            walk(edges[i][0], i)
    return out


# ── the evidence ─────────────────────────────────────────────────────────

def build_evidence(airport: Airport, rules: Rules,
                   pad_min_area_m2: float, law=None, cache=None) -> Evidence:
    """Derive every geometric input the scorer reads.  ``law`` and
    ``cache`` reach the FOUNDATION-SKIRT reader (spec §22): with a law a
    candidate pad covered by skirted placements is never minted, and the
    ground under the building keeps its design surface (owner RULINGS
    2026-09-10ag).  Without one every pad stands as 09c/10y leave it —
    the classify-only tools (``pipeline/__main__ explain``) pass theirs
    so no tool reads a different pad set from the build."""
    runway_polys = [(rw, runway_rectangle(rw)) for rw in airport.runways]
    runway_union = unary_union([p for _r, p in runway_polys]) if runway_polys \
        else Polygon()

    boundary = None
    if airport.boundaries:
        bs = [polygon_from(b.outer, b.holes) for b in airport.boundaries]
        bs = [b for b in bs if b is not None]
        boundary = unary_union(bs) if bs else None

    graded = set(rules.surfaces.graded_codes)
    apt_pav: list[tuple[str, Polygon]] = []
    dsf_raw: list[tuple[str, Polygon]] = []
    for p in airport.pavements:
        if int(p.surface) not in graded:
            continue
        poly = polygon_from(p.outer, p.holes)
        if poly is None or poly.area <= 0:
            continue
        (dsf_raw if p.id.startswith("dsf:") else apt_pav).append((p.id, poly))
    # RULINGS 2026-10-20ak / 20ax (#1158): pavement never crosses a pack
    # retaining wall — cut at the wall, each side its own shape
    wall_cut = _wall_cut(airport, rules)
    apt_pav, clip_a = clip_at_walls(apt_pav, wall_cut, rules.cells.min_area_m2)
    dsf_raw, clip_d = clip_at_walls(dsf_raw, wall_cut, rules.cells.min_area_m2)
    wall_clip = {k: clip_a[k] + clip_d[k] for k in clip_a}
    apt_union = unary_union([g for _i, g in apt_pav]) if apt_pav else Polygon()
    dsf_pav, dsf_dropped = _dsf_pavements(dsf_raw, apt_union, boundary, rules)
    pav = apt_pav + dsf_pav
    pavement_union = unary_union([g for _i, g in pav]) if pav else Polygon()

    node_xy = {nid: n.xy for nid, n in airport.taxi_nodes.items()}
    runway_nodes = {e.a for e in airport.taxi_edges if e.is_runway} | \
        {e.b for e in airport.taxi_edges if e.is_runway}
    if not runway_union.is_empty:
        prep = shapely.prepared.prep(runway_union)
        runway_nodes |= {nid for nid, xy in node_xy.items()
                         if prep.intersects(Point(xy))}
    taxi_edges = [(e.a, e.b, e.width_class, e.name)
                  for e in airport.taxi_edges if not e.is_runway]
    taxi_chains = chains_from_edges(node_xy, taxi_edges, runway_nodes, False)
    truck_edges = [(r.a, r.b, None, r.name) for r in airport.ground_routes]
    truck_chains = chains_from_edges(node_xy, truck_edges, (), True,
                                     len(taxi_chains))

    taxi_chains, leadins = _trim_leadins(taxi_chains, airport, rules)
    reach = _network_reach(taxi_edges, runway_nodes)
    reach_xy = {node_xy[n] for n in reach if n in node_xy}
    taxi_chains = [_dc.replace(c, runway_network=(
        c.line.coords[0] in reach_xy or c.line.coords[-1] in reach_xy))
        for c in taxi_chains]
    taxi_chains += _osm_taxiways(airport, taxi_chains, pavement_union,
                                 runway_union, rules, len(taxi_chains) + len(truck_chains))
    # a chain whose 1202 route states no width class is lettered by its
    # pavement's own width (master 2026-10-16, regL3 round 2)
    from .taxi_letter import letter_chains_by_width
    taxi_chains, letter_counts = letter_chains_by_width(taxi_chains, pavement_union,
                                                        law, runway_union)
    road_chains = _osm_roads(airport, truck_chains, pavement_union, rules,
                             len(taxi_chains) + len(truck_chains))
    parking = parking_polys(airport)

    # main's pad set FIRST, so the module's report state is the lane's
    base_pads = None
    if slope_witness(airport, law) is not None:
        base_pads = _pads(airport, rules, pad_min_area_m2, boundary,
                          pavement_union, runway_union, law, cache,
                          slope=False)[0]
    gained: list = []
    pads, dropped, skirted = _pads(airport, rules, pad_min_area_m2, boundary,
                                   pavement_union, runway_union, law, cache,
                                   gained=gained)
    if base_pads is not None and _same_pads(base_pads, pads):
        base_pads = None
    refused_ground = list(_ROUTE_OVER_GROUND)
    jetway_ground = [q for g in gained
                     for q in polygon_parts(g.intersection(pavement_union))
                     if q.area > 0.0]
    pad_union = unary_union([g for _i, g in pads]) if pads else Polygon()

    terminal = any(s.kind == "gate" for s in airport.startups) or any(
        w.tags.get("aeroway") == "terminal" for w in airport.osm_ways) or any(
        b.source.endswith(":terminal") for b in airport.buildings)
    return Evidence(runway_polys, runway_union, pav, pavement_union,
                    taxi_chains, truck_chains, pads, pad_union, boundary,
                    terminal, dropped, leadins, len(dsf_pav), dsf_dropped,
                    road_chains, parking, skirted, letter_counts, base_pads,
                    jetway_ground=jetway_ground, wall_clip=wall_clip,
                    refused_ground=refused_ground)


def parking_polys(airport: Airport) -> list[tuple[str, Polygon]]:
    """The mapped SURFACE car parks (#1854): closed ``amenity=parking``
    ways from every feed (the ``parking`` feed fills them; an aerodrome
    feed may carry one too — a way read twice unions to itself).  An
    ``underground`` car park is not the ground a page is drawn on: a
    garage under a forecourt says nothing about what the forecourt is."""
    out: dict[str, Polygon] = {}
    for w in airport.osm_ways:
        if not w.closed or w.tags.get("amenity") != "parking" or \
                w.tags.get("parking") == "underground":
            continue
        p = polygon_from(w.points[:-1])
        if p is not None:
            out.setdefault(f"osm:{w.id}", p)
    return list(out.items())


def _wall_cut(airport: Airport, rules: Rules):
    """The pack retaining walls pavement stops at (``classify/wall_clip``)."""
    from ..airport.wall_class import wall_class_components
    return cutting_walls(airport, wall_class_components(airport, rules.service),
                         rules.service)


def _network_reach(edges: _t.Sequence[tuple[int, int, str | None, str]],
                   runway_nodes: _t.Collection[int]) -> set[int]:
    """Node ids in a taxi-network component containing a runway node."""
    adj: dict[int, list[int]] = {}
    for a, b, _l, _n in edges:
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
    seen: set[int] = set(n for n in runway_nodes if n in adj)
    queue = list(seen)
    while queue:
        n = queue.pop()
        for m in adj.get(n, ()):
            if m not in seen:
                seen.add(m)
                queue.append(m)
    return seen


def _osm_roads(airport: Airport, truck_chains: list[Chain], pavement_union,
               rules: Rules, first_id: int) -> list[Chain]:
    """OSM road ways (``rules.osm_roads.highways``) as ground-vehicle
    centrelines ON pavement, deduped against the authored 1206 routes
    (the network stays senior); one chain per surviving way part."""
    orr = rules.osm_roads
    if not orr.enabled or pavement_union.is_empty:
        return []
    cover = unary_union([c.line for c in truck_chains]).buffer(orr.dedup_m) \
        if truck_chains else Polygon()
    out: list[Chain] = []
    for w in airport.osm_ways:
        if w.tags.get("highway") not in orr.highways or len(w.points) < 2:
            continue
        g = LineString(w.points).intersection(pavement_union)
        if not cover.is_empty:
            g = g.difference(cover)
        for part in line_parts(g):
            if part.length < orr.min_len_m:
                continue
            out.append(Chain(first_id + len(out), part, (None,) * (len(part.coords) - 1),
                             frozenset([f"osm:{w.id}"]), (False, False), True, (1, 1),
                             aisle=w.tags.get("service") == "parking_aisle"))
    return out


def _dsf_pavements(raw: list[tuple[str, Polygon]], apt_union, boundary,
                   rules: Rules) -> tuple[list[tuple[str, Polygon]], int]:
    """Admit draped DSF pavement pages (v1 ``read_dsf_pavements`` gates):
    inside the boundary + buffer; a page mostly ON apt.dat pavement is an
    overlay and only its remainder counts."""
    dp = rules.dsf_pavement
    gate = boundary.buffer(dp.boundary_buffer_m) if boundary is not None else None
    out: list[tuple[str, Polygon]] = []
    dropped = 0
    for pid, poly in raw:
        if gate is not None:
            parts = polygon_parts(poly.intersection(gate))
            if not parts:
                dropped += 1
                continue
            poly = max(parts, key=lambda g: g.area)
        if poly.area < dp.min_area_m2:
            dropped += 1
            continue
        if not apt_union.is_empty and \
                poly.intersection(apt_union).area / poly.area >= dp.overlay_fraction:
            dropped += 1
            for k, g in enumerate(polygon_parts(poly.difference(apt_union))):
                if g.area >= dp.remainder_min_m2:
                    out.append((f"{pid}#{k}", g))
            continue
        out.append((pid, poly))
    return out, dropped


def _osm_taxiways(airport: Airport, chains: list[Chain], pavement_union,
                  runway_union, rules: Rules, first_id: int) -> list[Chain]:
    """OSM ``aeroway=taxiway`` ways as centrelines where the apt.dat 1202
    network is silent: the parts on pavement, off the runways and not
    within ``dedup_m`` of an authored route (the network stays senior)."""
    ot = rules.osm_taxiways
    if not ot.enabled:
        return []
    cover = unary_union([c.line for c in chains]).buffer(ot.dedup_m) if chains \
        else Polygon()
    out: list[Chain] = []
    for w in airport.osm_ways:
        if w.tags.get("aeroway") != "taxiway" or w.closed or len(w.points) < 2:
            continue
        g = LineString(w.points).intersection(pavement_union)
        if not runway_union.is_empty:
            g = g.difference(runway_union)
        if not cover.is_empty:
            g = g.difference(cover)
        parts = [g] if g.geom_type == "LineString" else \
            [q for q in getattr(g, "geoms", ()) if q.geom_type == "LineString"]
        for part in parts:
            if part.length < ot.min_len_m:
                continue
            out.append(Chain(first_id + len(out), part, (None,) * (len(part.coords) - 1),
                             frozenset([f"osm:{w.id}"]), (False, False), False, (1, 1)))
    return out


def _trim_leadins(chains: list[Chain], airport: Airport, rules: Rules
                  ) -> tuple[list[Chain], list[Chain]]:
    """Drop the little dead-end lead-ins onto stands from the slicing set
    (user 2026-07-04): a LEAF chain (one end degree 1, not a runway
    contact) ending near a 1300 startup and no longer than the cap."""
    li = rules.leadin
    starts = [Point(s.xy) for s in airport.startups]
    if not starts or not chains:
        return chains, []
    kept: list[Chain] = []
    trimmed: list[Chain] = []
    for c in chains:
        ends = (Point(c.line.coords[0]), Point(c.line.coords[-1]))
        leaf = [c.end_degree[k] == 1 and not c.runway_contact[k] for k in (0, 1)]
        near = [any(ends[k].distance(s) <= li.ramp_start_trim_m for s in starts)
                for k in (0, 1)]
        if c.line.length <= li.max_len_m and any(leaf[k] and near[k] for k in (0, 1)):
            trimmed.append(c)
        else:
            kept.append(c)
    return kept, trimmed


#: §16g (10) (2): what :func:`_cluster_pads` last derived, for the
#: build's own say-line and the sidecar (``pipeline/publication``).
CLUSTER_PADS: dict[str, object] = {}

#: v1 ``dsf_reader.OBJECT_BUILDING_UNVOUCHED_ROLE`` — the footprint
#: cache's own verdict that a structure FAILED R18-2's vertical test.  A
#: ROLE LITERAL crossing the v1/v2 boundary (``blast.py`` reports it): v2
#: carries the cached role in ``Building.source`` as ``dsf:object:<role>``
#: (``airport/load.py`` :525), and v1 writes exactly two spellings —
#: ``OBJECT_BUILDING_ROLE`` ``"object"`` (passed) and this one.
#:
#: The gate is stated as "REFUSE the unvouched spelling", not "refuse
#: anything that is not ``object``", for the same reason the cluster half
#: counts ``unmeasured`` rather than refusing it: an UNRECOGNISED role is
#: not a measurement that failed.  ``airport/dsf.read_footprint_cache``
#: :355 already defaults a role-less cache row to ``"object"``, and a
#: fixture or a future writer naming its own role would otherwise be
#: refused by a gate that never measured it.  Over the real cache the two
#: formulations are the same set, which is v1's own gate exactly.
_OBJECT_BUILDING_UNVOUCHED_ROLE = "object_unvouched"

#: §16g (10) (12), issue #101: what the FALLBACK half's building-evidence
#: gate refused this pass, for the build's say-line and the sidecar beside
#: ``CLUSTER_PADS["refused"]`` (the cluster half's own rows).
PAD_REFUSED: dict[str, object] = {}
#: lane ``lk1fix``: the footprints the LAST ``_pads`` pass refused because a
#: 1202 route passes over them (``Evidence.refused_ground``)
_ROUTE_OVER_GROUND: list[Polygon] = []





def _same_pads(a: list, b: list) -> bool:
    """Two pad lists are the same set (ref and outline alike)."""
    return len(a) == len(b) and all(
        ra == rb and ga.equals_exact(gb, 1e-9) for (ra, ga), (rb, gb) in zip(a, b, strict=True))


def _cluster_pads(airport: Airport, law, airside=None,
                  slope: bool = True) -> list[Polygon]:
    """The pad polygons of :func:`cluster_pad_pieces`, in its order."""
    return [g for _i, _c, g in cluster_pad_pieces(airport, law, airside, slope)]


def cluster_pad_pieces(airport: Airport, law, airside=None, slope: bool = True,
                       bridge_m: "float | None" = None) -> list[tuple]:
    """THE MINT's own pieces ``(piece id, cluster, polygon)``
    (``geom.cluster_outlines``), its counters in :data:`CLUSTER_PADS`;
    ``bridge_m`` overrides ``[placement] post_bridge_gap_m`` for the dry
    rule-2a arm (``tools/pad_gap_diff.py``, which reads the pad population
    through this one call).

    §16g (10) (2): ONE pad polygon per CLUSTER — the union of its
    member bodies' footprint rings (``PlanCluster.rings``, the §16g (7)
    (1) outlines), in the planar frame's metres.

    A cluster whose plan predates ``Part.rings`` carries none and is
    SKIPPED (counted): a box union is not a footprint and 13ci measured
    what pricing one costs.  Returns the polygons in the clusters' own
    order; the caller sorts and gates them.

    TWO CORRECTIONS, both MEASURED on the closing HECA arm, and both
    stated at THIS one derivation site rather than as per-consumer
    vetoes (CLAUDE.md's own preference).

    (a) THE OUTLINE IS CLOSED AT THE TOUCH TOLERANCE.  A cluster's bodies
    chain because their footprints come within ``footprint_touch_m``, and
    that is NOT the same as their simplified rings overlapping: 107 of
    HECA's 2,485 clusters came out DISJOINT in plan, the largest in TEN
    pieces over 259,443 m2.  A cluster in ten pieces is not one pad, so
    the union is closed by the same tolerance the chain was made with
    (a dilate/erode at ``footprint_touch_m``, mitred so no vertex count
    explodes) and then simplified back.  A cluster still in pieces after
    that really is apart in plan and each piece stands as its own pad.

    (b) THE GROUND FLOOR OWNS THE GROUND.  (10) (1) splits a touching
    chain at a floor, and at HECA 519 pairs of the resulting clusters
    OVERLAP IN PLAN — because a building's floors stack over ONE
    footprint, and two regions cannot occupy the same ground.  Read as
    two pads that is 369 ``pad_cluster_mismatch`` rows; read as what it
    is, it is one building whose upper floors stand ON the lower one.
    So where two clusters overlap, the pad goes to the one with the LOWER
    authored ground floor and the overlap is SUBTRACTED from the higher;
    a cluster left with nothing mints no pad at all and is counted
    (``over_another``) — it stands on the pad beneath it, which is
    exactly what §13 / §16a already say about an elevated body and its
    carrier."""
    CLUSTER_PADS.clear()
    cl = getattr(airport, "clusters", None) or ()
    if law is None or not cl:
        return []
    st = law.tables.structures.placement
    if not bool(st.pad_from_cluster):
        CLUSTER_PADS.update(disarmed=True, clusters=len(cl))
        return []
    # §46 (9) census row 4: ``Cluster.rings`` are OBJ8 footprint rings
    # under a DSF placement — INPUT, so the ENTRY projection
    to_xy = airport.frame.entry()
    # §16g (10) (11) ONE CUTTER, AND IT IS THE ARRANGEMENT'S (lane
    # ``v2padqp``; RULINGS 2026-09-14ax already ruled the CLIP belongs to
    # ``planar/overlay.airside_clip``, where the faces have ROLES).  The
    # ``airside`` handed here is the only union available at evidence time
    # — every apt.dat pavement page — and it does not merely clip: rule 4
    # SPLITS the outline at it, so one cluster came out as several pads
    # while the census (which clips with the PLANAR role faces) saw one
    # piece.  MEASURED at LEMD: the T4 cluster ``unit:25#843/0`` is ONE
    # census piece of 94,301 m2 against the mint's ``building34`` /
    # ``35`` / ``36`` — and that row is the owner's own garage.  With the
    # arrangement clip armed the outline is therefore NOT pre-cut here;
    # with it disarmed this union is still the only guard against a
    # derived pad eating the apron (14ah: 94,795 m2, 13,637 airside
    # vertices), so it stands.
    _mint_airside = None if bool(st.pad_airside_clip) else airside
    # issue #14 (``welded-deck-spec.md`` §2 (1)): the welded decks' shades
    # leave every outline — the SAME reading ``constraints/cluster_pad``
    # censuses with
    # ...and so does every BASE SLAB's open part (owner RULINGS 2026-10-10o
    # (B), issue #229: the flat plane at the base of objects is pavement,
    # never a pad) and, issue #516 (owner RULINGS 2026-09-13bi / 13cm), a
    # sloped deck's ground where it rises through the natural ground —
    # ``geom.base_slab.pad_shades``, the ONE shade path the census takes too
    _lw = base_slab_law(law)
    shades = pad_shades(getattr(airport, "partition", None), to_xy, _lw,
                        pad_shade_extra(airport),
                        witness_faces(_lw))
    # §16g (10) (12), issue #101 (owner RULINGS 2026-10-02v (3)): v1's two
    # PAD-ADMISSION gates.  The thresholds come from the ONE reading the
    # census takes too (``law.tables.pad_admission``) and the OSM half from
    # the ONE predicate it takes too (``geom.osm_building_evidence`` over
    # the same ``Airport.buildings``), so a cluster this site refuses is a
    # cluster ``constraints/cluster_pad`` refuses.
    _refused: list[dict] = []
    got, counts = cluster_outlines(cl, to_xy, float(st.footprint_touch_m),
                                   airside=_mint_airside,
                                   # §16g (10) (7): LEAVES GET NO PAD
                                   walled_only=True,
                                   min_m2=float(st.cluster_pad_min_m2),
                                   shades=shades,
                                   # issue #73 rule 2a: a post that
                                   # still chains closes the outline
                                   bridge_m=float(getattr(st, "post_bridge_gap_m", 0.0)
                                                  if bridge_m is None else bridge_m),
                                   admission=pad_admission(law),
                                   osm_evidence=cluster_building_evidence(
                                       getattr(airport, "buildings", ()) or ()),
                                   refused=_refused,
                                   # owner RULINGS 2026-10-19w: a cluster
                                   # under the bar whose seat would float
                                   # over the slope pads anyway
                                   slope=slope_witness(airport, law) if slope else None,
                                   # owner RULINGS 2026-11-19k (2): a taxi
                                   # route never crosses a building
                                   routes=RouteWitness(airport))
    CLUSTER_PADS.update(counts)
    # the refusals, LISTED with ref + gate + measured value (and the
    # footprint's length/width, which issue #229 reads)
    CLUSTER_PADS["refused"] = _refused
    CLUSTER_PADS["deck_shade_m2"] = round(shades.area, 1) if shades is not None else 0.0
    # #2091 R3: the welded decks' own ground slabs left IN the outlines
    from ..geom.cluster_outline import deck_shades as _deck_shades
    _raw = _deck_shades(getattr(airport, "partition", None), to_xy)
    CLUSTER_PADS["deck_floor_m2"] = (0.0 if _raw is None else round(
        _raw.area if shades is None else _raw.difference(shades).area, 1))
    CLUSTER_PADS["base_slab_m2"] = round(sum(
        g.area for g in slab_polygons(getattr(airport, "partition", None),
                                      to_xy, _lw, witness_faces(_lw))), 1)
    _sunk = getattr(airport, "sunken_ramps", None)
    CLUSTER_PADS["sunken_ramp_m2"] = round(_sunk.area, 1) if _sunk is not None else 0.0
    CLUSTER_PADS["area_m2"] = round(sum(g.area for _i, _c, g in got), 1)
    return got




def _note_follower(b, p, group: str) -> None:
    line = f"agp_follower_no_pad: {b.source} {b.id} {p.area:.0f} m2 {group}"
    PAD_REFUSED.setdefault("agp_follower_notes", []).append(line)
    print(f"  [pads] {line}")


def _agp_followed(airport: Airport, law, admitted: tuple) -> dict[int, str]:
    """#2116 R2 G1: building index -> group id for every admitted footprint
    lying ``[agp] pad_cover_min`` inside a governed group's follower plan
    (``airport/agp_plan``); the governor keeps its pad."""
    PAD_REFUSED["agp_follower_notes"] = []
    if law is None or not getattr(airport, "agp_groups", ()):
        return {}
    from ..airport.agp_plan import follower_cover, follower_plans
    plans = follower_plans(airport, law)
    if not plans:
        return {}
    cover_min = float(law.tables.structures.agp.pad_cover_min)
    out: dict[int, str] = {}
    for k, b in enumerate(airport.buildings):
        if not b.source.startswith(admitted):
            continue
        p = polygon_from(b.outer, b.holes)
        if p is None or p.area <= 0:
            continue
        hit = follower_cover(plans, p)
        if hit is not None and hit[1] >= cover_min:
            out[k] = hit[0].group
            _note_follower(b, p, f"{hit[0].group} {hit[0].row} cover {hit[1]:.2f}")
    return out


def _pads(airport: Airport, rules: Rules, min_area: float, boundary,
          pavement_union, runway_union, law=None, cache=None, slope: bool = True,
          gained=None
          ) -> tuple[list[tuple[str, Polygon]], int, list[str]]:
    """Building footprints -> pads: union coincident/stacked footprints
    (a terminal is several facade pieces on one outline), keep those
    inside the boundary (else near pavement), fold tiny ones (RULINGS
    2026-08-24 :1687), never over a runway.

    THE SKIRTED PAD IS NEVER MINTED (owner RULINGS 2026-09-10ag; spec
    §22.2).  This is the ONE derivation site: a pad dropped here is
    dropped before ``pad_union``, so every region that differences
    itself by the pads (``roles.classify`` :168 / :315) simply covers
    the footprint and the ground under the building keeps its design
    surface — no hole, no new shape class, no per-consumer veto.

    §16g (10) (2) THE PAD IS THE CLUSTER (owner RULINGS 2026-09-14x,
    verbatim: *"pads must match building clusters, no building, or
    cluster can span multiple pads ... they should match exactly"*).
    Where the pack has been partitioned into CLUSTERS
    (``Airport.clusters``, ``planar/cluster.py``) each cluster's own
    OUTLINE UNION is ONE pad candidate — one pad per cluster, never
    unioned with a neighbouring cluster's, which is the whole of "match
    exactly": two clusters that touch at different floors are two
    buildings and the ground between their pads terraces by §23.  The
    admitted footprints NO cluster covers keep the pre-14x reading (one
    ``unary_union``, its connected parts) — (10) (2)'s "the
    footprint-cache pads are the fallback where the plan has no
    cluster".  Every gate below — the runway difference, ``min_area``,
    the boundary and §22.2's skirt drop — is unchanged and applies to
    both halves.  ``[placement] pad_from_cluster = false`` restores the
    pre-14x derivation exactly and is this law's matched base arm.

    MEASURED dry on HECA's round-6 frame: 414 emitted pads / 870,563 m2
    become 401 cluster pads / 1,541,286 m2 at the same
    ``[building_pad] min_area_m2`` — the COUNT is unchanged and the
    covered area is the pack's true footprints replacing the footprint
    cache's."""
    _ROUTE_OVER_GROUND.clear()
    polys = []
    admitted = tuple(rules.buildings.sources)
    # §16g (10) (12) THE BUILDING-EVIDENCE GATE ON THE FALLBACK HALF TOO
    # (issue #101; owner RULINGS 2026-10-02v (3)).  The fallback's
    # ``dsf:object`` rings come from v1's footprint CACHE
    # (``airport/load.py`` :525), so v1's TALL-BASE FILL is already baked
    # into that population — ``object_footprints.structure_ring`` refused
    # the weld class before the ring was ever written.  R18-2's
    # BUILDING-EVIDENCE gate is not: v1 closed it in its PIPELINE
    # (``pipeline._collect_dsf_object_building_footprints``), after the
    # cache, and v2 admitted every cached ring whatever its role.  The
    # role IS the cache's verdict and v2 carries it verbatim in the source
    # spelling — ``dsf:object:object`` is v1's ``OBJECT_BUILDING_ROLE``
    # (the vertical test passed), ``dsf:object:object_unvouched`` is not —
    # so the gate is v1's, read off the same string: a ring the cache
    # marked UNVOUCHED is admitted only on an intersecting OSM building,
    # and without one it is an apron slab / barrier / vehicle hull and
    # seeds no pad.  ``_osm_ev`` None (no mapped building anywhere) is NOT evidence
    # of absence and leaves the gate resting on the role alone, exactly as
    # v1 states.
    _st = law.tables.structures.placement if law is not None else None
    _fallback_gate = bool(_st is not None
                          and getattr(_st, "building_evidence", False))
    # #2116 R2 G1 (owner RULINGS 2026-11-16r/s/t): A FOLLOWER OF A GOVERNED
    # AGP GROUP MINTS NO PAD.  X-Plane seats it at its GROUND_PT on the
    # group's datum; a footprint lying ``[agp] pad_cover_min`` inside its
    # plan (``airport/agp_plan``) would mint a pad on the per-body DEM
    # datum fronting nothing.  Dropped here, before ``pad_union``, like the
    # skirted pad: zones / lots / roads cover the footprint.  A footprint
    # admitted only on the evidence of a refused one is refused with it.
    _followed = _agp_followed(airport, law, admitted)
    _osm_ev = osm_building_evidence(airport.buildings) if _fallback_gate else None
    _osm_kept = (osm_building_evidence([b for k, b in enumerate(airport.buildings)
                                        if k not in _followed])
                 if _fallback_gate and _followed else _osm_ev)
    _n_unvouched = _n_osm = _n_mouth = _n_follow_ev = 0
    # owner RULINGS 2026-11-19k (2): A TAXI ROUTE NEVER CROSSES A BUILDING
    # -- a footprint a 1202 route passes over is a deck's or a trench
    # frame's ground, never a pad; one the route ends at is kept
    _routes = RouteWitness(airport)
    _route_over: list[dict] = []
    _over_ground: list[Polygon] = []
    # #1747 (owner RULINGS 2026-11-06b (6)): a footprint-cache ring the
    # tunnel mouths' walls reach into (deeper than the touch tolerance the
    # footprints chain at) was WELDED from those walls, and a weld's members
    # cannot be told apart: it mints no pad (``airport/entrance_shade``)
    # #1971: a deck stack's floor and walls likewise (``Airport.stack_shade``)
    from ..geom.cluster_outline import with_shade as _with_shade
    _mouths = _with_shade(getattr(airport, "entrance_shade", None),
                          getattr(airport, "stack_shade", None))
    _touch = float(law.tables.structures.placement.footprint_touch_m) if law is not None else 0.0
    for k_b, b in enumerate(airport.buildings):
        if not b.source.startswith(admitted) or k_b in _followed:
            continue
        p = polygon_from(b.outer, b.holes)
        if p is None or p.area <= 0:
            continue
        if (_fallback_gate
                and b.source == f"dsf:object:{_OBJECT_BUILDING_UNVOUCHED_ROLE}"):
            if _osm_ev is None or not _osm_ev(p):
                _n_unvouched += 1
                continue
            if _followed and (_osm_kept is None or not _osm_kept(p)):
                _n_follow_ev += 1
                _note_follower(b, p, "evidence of a refused footprint")
                continue
            _n_osm += 1
        if (_mouths is not None and b.source.startswith("dsf:object")
                and p.buffer(-_touch).intersects(_mouths)):
            _n_mouth += 1
            continue
        _rk, _rin = _routes.read(p)
        if _rk == OVER:
            _route_over.append({"id": b.id, "source": b.source,
                                "area_m2": round(p.area, 1),
                                "route_inside_m": _rin})
            _over_ground.append(p)
            continue
        polys.append(p)
    PAD_REFUSED["fallback_no_building_evidence"] = _n_unvouched
    PAD_REFUSED["agp_follower"] = len(_followed) + _n_follow_ev
    PAD_REFUSED["fallback_tunnel_mouth"] = _n_mouth
    PAD_REFUSED["fallback_taxi_route_over"] = _route_over
    _ROUTE_OVER_GROUND[:] = _over_ground
    # lane ``padgates101b``: the OSM half's own count on this half — the
    # sweep read ``osm_vouched`` 0 everywhere because that counter is the
    # CLUSTER half's alone, and the OSM half was firing here unseen
    PAD_REFUSED["fallback_osm_vouched"] = _n_osm
    # §16g (10) (5) A DERIVED PAD NEVER TAKES AIRSIDE GROUND (owner
    # RULINGS 2026-09-14ah).  At EVIDENCE time the airside is what the
    # apt.dat surface says it is — the runway slabs and every 110
    # pavement page — which is exactly the population the roles are
    # scored from; a pad is clipped out of all of it.  Round 2 measured
    # the alternative: 94,795 m2 of apron taken by pads moved 13,637
    # airside vertices through 09-01g's weld.
    _airside = unary_union([g for g in (runway_union, pavement_union)
                            if g is not None and not g.is_empty])
    cluster_pads = _cluster_pads(airport, law,
                                 None if _airside.is_empty else _airside, slope)
    cu = None
    # issue #14 (``welded-deck-spec.md`` §2 (2)): a FALLBACK footprint is
    # trimmed by the welded decks' shades BEFORE the cover test — a deck
    # never re-enters as a v1 footprint or an OSM ``building=roof``
    if polys:
        _lw = base_slab_law(law)
        _shades = pad_shades(getattr(airport, "partition", None),
                             airport.frame.entry(), _lw,
                             pad_shade_extra(airport),
                             witness_faces(_lw))
        if _shades is not None:
            trimmed = []
            for p in polys:
                if p.intersects(_shades):
                    p = p.difference(_shades)
                    if not p.is_valid:
                        p = p.buffer(0.0)
                trimmed.extend(polygon_parts(p))
            polys = [p for p in trimmed if p.area > 0.0]
    if cluster_pads:
        # the FALLBACK half: only the footprints no cluster covers
        cu = unary_union(cluster_pads)
        polys = [p for p in polys
                 if p.intersection(cu).area < 0.5 * p.area]
    if not polys and not cluster_pads:
        return [], 0, []
    parts = list(cluster_pads)
    if polys:
        fb = unary_union(polys)
        if cu is not None and not cu.is_empty and fb.intersects(cu):
            # ...AND ONLY THE GROUND NO CLUSTER COVERS (lane ``hecabodies``,
            # issue #6 / HECA-1: "a building shape must never be nested
            # inside another").  A fallback footprint under the 50 % bar
            # was admitted WHOLE, so the part of it a cluster pad already
            # stands on became TWO pads at once; the arrangement gave the
            # overlap to one of them and the owner read "two building20's,
            # one inside the other" (the concrete slab's 9,605 m2 pad over
            # 2,281 m2 of the T3_20 cluster pad).  Every overlapping pad
            # pair at HECA is of this kind (21 base).  The cluster pad owns
            # its ground; the fallback keeps the rest, never under it.
            fb = fb.difference(cu)
            # A fallback remnant ENCLOSED by a cluster pad (it fills one of
            # the pad's holes) is not a second building inside the first:
            # it is ABSORBED into the pad that encloses it ("only the larger
            # footprint should matter", HECA-1).
            shells = [Polygon(q.exterior) for q in parts]
            tree = STRtree(shells)
            keep = []
            for q in polygon_parts(fb):
                host = [int(k) for k in tree.query(q, predicate="covered_by")]
                if host:
                    k = max(host, key=lambda i: parts[i].area)
                    merged = parts[k].union(q)
                    if merged.geom_type == "Polygon":
                        parts[k] = merged
                        continue
                keep.append(q)
            fb = unary_union(keep) if keep else None
        if fb is not None and not fb.is_empty:
            parts.extend(polygon_parts(fb))
    # #6: NEVER ONE SHAPE INSIDE ANOTHER, cluster or fallback alike, read on
    # the shells the arrangement's sliver weld will close (lane nestedpads)
    parts = _absorb_enclosed(
        parts, float(law.tables.emit.identity.weld_spacing_m)
        if law is not None else 0.0)
    # THE TERMINAL PAD TAKES ITS JETWAYS (owner RULINGS 2026-10-16b (1)):
    # every jetway the scenery declares joins the pad it serves — here, at
    # the ONE derivation site, so the arrangement's apron cut (23a) and
    # every pad consumer inherit the expanded outline
    parts = _with_jetways(parts, airport, law, cache, runway_union, gained)
    # A PAD NEVER FILLS A MAPPED CUTTING (issue #1179): the corridor of
    # every ``cutting=*`` road / railway leaves every pad part here, at the
    # one derivation site, so every pad consumer inherits it
    from .pad_cut_corridor import trim_cut_corridors
    parts = trim_cut_corridors(parts, airport, law)
    gate = boundary if boundary is not None else pavement_union.buffer(200.0)
    # RULINGS 2026-09-14ax: THE PAD CLIP IS THE ARRANGEMENT'S, NOT THIS
    # SITE'S.  Round 1 clipped every pad here by ``runway_union |
    # pavement_union`` and MEASURED the reason it cannot live here: at
    # EVIDENCE time no role has been scored, so that union is every
    # apt.dat pavement page — the groundside lots and islands included —
    # where §16g (10) (5) names the runway family, the taxi family and
    # the apron.  The clip now runs in ``planar/overlay.build_arrangement``
    # against the FACES, which have roles.  The runway difference below is
    # the shipped pre-14as one and is unchanged.
    # §16g (10) (11) A CLUSTER PIECE IS ONE PAD REF, NEVER RE-CUT (lane
    # ``v2padqp``; RULINGS 2026-09-15h, attributed by ``v2padcluster`` r5).
    # The cluster is cut ONCE by ``geom.cluster_outlines`` (the closed
    # outline's components, then the airside clip — the ``/k`` ids).  This
    # loop then cut the SAME polygon a second time — the runway difference,
    # ``polygon_parts`` — and gave each piece its OWN ``building{N}``, so
    # one cluster stood on two pads and the census read it as the
    # ``pad_cluster_mismatch`` (10) forbids: 11 of HECA's 12 rows and all
    # 3 of LEMD's, the T4 terminal (the owner's garage cluster) among them.
    # A part therefore takes ONE ref and its surplus pieces the tree's own
    # SPLIT SPELLING ``ref#k`` (``classify/roles`` :718, read back by
    # ``publication`` :597/:672 and ``constraints/structures``), which every
    # consumer already groups by base ref.  Pricing is unchanged: the pad
    # rows are per FACE (``constraints/pads._pad_groups``), not per ref.
    out: list[tuple[str, Polygon]] = []
    dropped = 0
    minted = 0
    # #336: a rules stub without the key keeps the pre-#336 gate
    gate_near_m = float(getattr(rules.buildings, "pad_gate_near_m", 0.0))
    for part in sorted(parts,
                       key=lambda g: (round(g.bounds[1]), round(g.bounds[0]))):
        if not runway_union.is_empty and part.intersects(runway_union):
            part = part.difference(runway_union)
        k = 0
        ref = f"building{minted + 1}"
        for piece in polygon_parts(part):
            if piece.area < min_area:
                dropped += 1
                continue
            if not _inside_gate(piece, gate, gate_near_m,
                                pavement_union if boundary is not None else None):
                dropped += 1
                continue
            out.append((ref if k == 0 else f"{ref}#{k}", piece))
            k += 1
        if k:
            minted += 1
    # THE BARE-GROUND BODY PAD IS WITHDRAWN (owner RULINGS 2026-09-11q;
    # spec §11b (1)).  Round 5 minted a pad here from each bare-ground
    # body's own plan footprint (LEMD pads 123 -> 503) and MEASURED it
    # worse at the owner's own site: a rigid plane cut into sloping
    # ground STEPS wherever an unpadded neighbour straddles its edge
    # (the three rows' worst body 1.94 -> 3.33 m, ``pad_flat`` verify
    # rows 39 -> 98, HECA's released T3 bodies +1.5 -> +8.7 m).  The
    # colonnade's columns carry 2.63 m of authored relief BECAUSE the
    # real ground slopes there; a flat pad fights the authoring.  A body
    # on bare ground now takes FOOT ROWS priced as ground targets
    # (``constraints/foot_rows.py``, §11b (2)) and NO pad entity, so
    # this derivation mints pads from the OSM alone again.  A body
    # standing INSIDE an OSM pad still gets that pad's relief offsets
    # (``constraints/pad_relief.py``, §11a (2)) — unchanged.
    return _drop_skirted(airport, law, cache, out, dropped)


#: Issue #68 (lane ``padgate``): a pad piece is INSIDE the airport when at
#: least this fraction of its AREA lies in the gate.  The gate read one
#: arbitrary point (``representative_point``) and so dropped OTHH's
#: terminal cluster pad (74,193 m2, 74 % inside, the owner's site
#: 25.2599127, 51.6149444 inside it) because GEOS put that point 10.5 m
#: past the boundary in a concave outline.  MEASURED over every cluster
#: pad piece of two OTHH captures (main b7c98072, othhjunction 3a29689b):
#: 0.25 keeps every piece the point test kept (0 lost) and admits the
#: pieces standing mostly inside (+2 / +1); 0.5 would lose one piece the
#: point test kept; any-intersection would admit a 29,791 m2 piece only
#: 3.8 % inside.
PAD_GATE_MIN_FRACTION = 0.25


def _inside_gate(piece, gate, near_m: float = 0.0, pavement=None) -> bool:
    """A pad piece is admitted by the AREA it has inside ``gate``, never by
    one representative point (#68).

    A BUILDING ON THE AIRPORT'S OWN PAVEMENT IS THE AIRPORT'S (#1961):
    ``pavement`` (the apt.dat pavement union the mint already holds) is a
    second reading of "inside the airport" — a piece standing on it by the
    same ``PAD_GATE_MIN_FRACTION`` of its area is admitted wherever the
    author drew the ``130`` boundary.  The site: LFMN's boundary stops at
    the airside, so the Terminal 1 cluster pad (32,708 m2, 43.66492,
    7.21257) — 100 % on the pack's own apt.dat apron, 254 m outside the
    boundary — was dropped with 17 more terminal pieces (85,423 m2 in all),
    and the terminal stood on the apron with no pad.  A piece on no
    pavement of the airport (the city blocks of the same pack, 0.4–6 km
    out) is still dropped.

    A PACK BUILDING JUST OUTSIDE THE BOUNDARY GETS A PAD (owner RULINGS
    2026-10-04e (2), issue #336: "yes give the third cargo terminal a
    pad"): a piece with NO area inside the gate is admitted when it stands
    within ``near_m`` (``[buildings] pad_gate_near_m``) of it.  SPJC
    ``dsf:fac201`` (Cargo_Terminal, 3,542 m2) stands 0.47 m beyond the
    apt.dat boundary, facing ``building16`` across the truck court.  A
    piece STRADDLING the gate is still judged by its area alone -- unless it
    reaches no further than ``near_m`` INTO it: "within ``near_m`` of the
    boundary" reads the same on both sides of the line (#2356 L0, X-Plane's
    metre scale: OTHH's 54,663 m2 garage pad stood 0.18 m outside in the
    engine's old frame and crosses by a 62 m2 sliver where X-Plane draws it;
    the sliver dropped the whole pad and about 50 bodies lost their ground)."""
    if gate.contains(piece):
        return True
    inside = piece.intersection(gate).area if gate.intersects(piece) else 0.0
    if inside >= PAD_GATE_MIN_FRACTION * piece.area and inside > 0.0:
        return True
    if pavement is not None and not pavement.is_empty and pavement.intersects(piece):
        paved = piece.intersection(pavement).area
        if paved > 0.0 and paved >= PAD_GATE_MIN_FRACTION * piece.area:
            return True
    if near_m <= 0.0 or piece.distance(gate) > near_m:
        return False
    return inside == 0.0 or not piece.intersects(gate.buffer(-near_m))


#: #6 (lane ``nestedpads``): a pad standing at least this far (m2) into a
#: hole of another pad's weld-closed shell is NESTED — a numerical floor for
#: the overlay's slivers, far below any building (the owner's lobe 2,300 m2).
NESTED_MIN_M2 = 1.0


def _weld_closed(g, weld_m: float):
    """``g`` as the arrangement will see it: every gap narrower than the
    sliver weld (``emit.identity.weld_spacing_m``) closed, never shrunk —
    a morphological closing unioned with ``g`` itself."""
    if weld_m <= 0.0:
        return g
    c = g.buffer(weld_m, join_style=2).buffer(-weld_m, join_style=2)
    c = unary_union([g, c]) if c.is_valid and not c.is_empty else g
    return c if c.geom_type == "Polygon" else g


def _absorb_enclosed(parts: list, weld_m: float = 0.0) -> list:
    """HECA-1 (#6): "a building shape must never be nested inside another;
    only the larger footprint matters".  A pad reaching into ANOTHER pad's
    hole is merged with the pad around it into ONE outline — whichever
    half each came from, whichever is larger.

    The hole is read on the WELD-CLOSED shell (lane ``nestedpads``): at
    the owner's site the concrete slab's pad ``building19`` (7,303 m2) is
    a U at classify time whose mouth is under half a metre, and the
    arrangement's sliver weld (``weld_spacing_m``, 1.0 m) closes that
    mouth into a hole with a 2,300 m2 lobe of the T3_20 cluster pad
    ``building22`` standing in it — MEASURED: closing the U at 0.5 m
    already leaves a 2,300 m2 hole.  A shell test on the raw rings never
    sees it, so the enclosure is read on :func:`_weld_closed` and the
    merged outline carries the closed mouth, so the arrangement has no
    gap to re-open.

    MEASURED before this test: a pad lying wholly inside another pad's
    outline (the T3_20 lobe after the fallback difference, lane
    ``hecabodies``) — the ``weld_m = 0`` case, unchanged."""
    if len(parts) < 2:
        return parts
    alive: list = list(parts)
    for _pass in range(4):
        changed = False
        closed = [None if g is None else _weld_closed(g, weld_m) for g in alive]
        shells = [Polygon() if c is None else Polygon(c.exterior) for c in closed]
        tree = STRtree(shells)
        for i in sorted(range(len(alive)),
                        key=lambda k: 0.0 if alive[k] is None else alive[k].area):
            q = alive[i]
            if q is None:
                continue
            hosts = []
            for k in tree.query(q, predicate="intersects"):
                k = int(k)
                h = alive[k]
                if k == i or h is None or closed[k] is None \
                        or not list(closed[k].interiors):
                    continue
                # the part of q standing in a hole of the host's closed shell
                inside = q.intersection(shells[k]).difference(closed[k])
                if inside.area > NESTED_MIN_M2:
                    hosts.append((k, inside))
            if not hosts:
                continue
            k, inside = max(hosts, key=lambda h: alive[h[0]].area)
            # the pad around takes the WHOLE hole the other stands in — the
            # ground between them too (the larger footprint's shell): a
            # courtyard holding a building is not a gap to terrace
            filled = [Polygon(r) for r in closed[k].interiors]
            filled = [h for h in filled
                      if h.intersection(inside).area > NESTED_MIN_M2]
            merged = unary_union([closed[k], q, *filled])
            if merged.geom_type != "Polygon" and weld_m > 0.0:
                # two pads meeting at a point / across a sub-weld gap: the
                # weld closes it, so the merged outline carries it closed
                merged = unary_union([merged, merged.buffer(
                    weld_m, join_style=2).buffer(-weld_m, join_style=2)])
            if merged.geom_type != "Polygon":
                continue
            keep, drop = (k, i) if alive[k].area >= q.area else (i, k)
            alive[keep] = merged
            alive[drop] = None
            closed[keep] = _weld_closed(merged, weld_m)
            shells[keep] = Polygon(closed[keep].exterior)
            closed[drop] = None
            changed = True
        if not changed:
            break
    return [q for q in alive if q is not None]


#: what the last :func:`_with_jetways` did (the report): jetways found and
#: their source, attached, and the area each pad grew by
JETWAY_PADS: dict[str, _t.Any] = {}


def _with_jetways(parts: list, airport: Airport, law, cache, runway_union,
                  gained: "list | None" = None) -> list:
    """Each pad part unioned with the declared jetways it serves (owner
    RULINGS 2026-10-16b (1); ``airport/jetways``): a jetway serves the part
    whose outline is nearest its ROOT, within ``[building_pad]
    jetway_root_reach_m``.  A jetway never takes runway ground (14ah).
    ``gained``, when given, receives what each grown part took in."""
    from ..airport.jetways import JETWAYS, declared_jetways
    JETWAY_PADS.clear()
    bp = law.tables.structures.building_pad if law is not None else None
    reach = None if bp is None else bp.jetway_root_reach_m
    if not parts or reach is None:
        return parts
    jets = declared_jetways(airport, law, cache)
    JETWAY_PADS.update({"found": len(jets), "source": JETWAYS.get("source"),
                        "no_footprint": JETWAYS.get("no_footprint", 0),
                        "attached": 0, "grown_m2": []})
    if not jets:
        return parts
    tree = STRtree(parts)
    add: dict[int, list] = {}
    for j in jets:
        root = Point(j.root)
        near = [int(k) for k in tree.query(root.buffer(float(reach)))]
        if not near:
            continue
        k = min(near, key=lambda i: parts[i].distance(root))
        if parts[k].distance(root) > float(reach):
            continue
        g = Polygon(j.ring)
        if not g.is_valid:
            g = g.buffer(0.0)
        # the root's own gap to the outline joins with it (a pack anchor a
        # few metres off the facade must not leave the jetway an island)
        from shapely.ops import nearest_points
        q = nearest_points(parts[k].boundary, root)[0]
        half = float(bp.jetway_half_width_m or 0.0)
        if q.distance(root) > 0.0 and half > 0.0:
            g = g.union(LineString([q, root]).buffer(half, cap_style=2))
        add.setdefault(k, []).append(g)
        JETWAY_PADS["attached"] += 1
    out = list(parts)
    for k, gs in add.items():
        grown = unary_union([out[k], *gs])
        if runway_union is not None and not runway_union.is_empty:
            grown = grown.difference(runway_union)
        grown = max(polygon_parts(grown), key=lambda q: q.area) \
            if grown.geom_type != "Polygon" else grown
        JETWAY_PADS["grown_m2"].append(round(grown.area - out[k].area, 1))
        if gained is not None:
            gained.append(grown.difference(out[k]))
        out[k] = grown
    return out


def _drop_skirted(airport: Airport, law, cache, pads: list[tuple[str, Polygon]],
                  dropped: int) -> tuple[list[tuple[str, Polygon]], int, list[str]]:
    """Owner RULINGS 2026-09-10ag: a pad whose area is covered by SKIRTED
    placements (``airport/skirt.py``) and whose DEM relief stays inside
    the shallowest of their skirt depths is NEVER MINTED — the building
    sits on the sloping ground, its high side buried and its low side
    exposed, so no flat pad and no ramp is needed.  Relief beyond the
    skirt, a skirt-less building, or a pad the skirted footprints do not
    cover: the pad stands exactly as 09c / 10y / 10ah leave it.

    Returns ``(pads kept, ``dropped`` unchanged, the drop lines)``; the
    refs are renumbered so ``buildingN`` stays contiguous."""
    from ..airport import skirt as _skirt
    if law is None or not pads or not law.tables.structures.skirt.drops_pad:
        return pads, dropped, []
    cover = law.tables.structures.skirt.pad_cover_fraction
    depths, cache = _skirt.skirted_placements(airport, law, cache)
    if not depths:
        return pads, dropped, []
    prints: list[tuple[Polygon, float]] = []
    for o in airport.dsf_objects:
        s = depths.get(o.id)
        if s is None or not o.resolved_path:
            continue
        fp = _skirt.placement_footprint(cache, o.resolved_path, law,
                                        o.xy, o.heading_deg)
        if fp is not None and not fp.is_empty and fp.area > 0.0:
            prints.append((fp, s))
    if not prints:
        return pads, dropped, []
    tree = STRtree([g for g, _s in prints])
    kept: list[tuple[str, Polygon]] = []
    lines: list[str] = []
    for ref, poly in pads:
        parts: list = []
        s: float | None = None
        for i in tree.query(poly, predicate="intersects"):
            g = prints[int(i)][0].intersection(poly)
            if g.is_empty or g.area <= 0.0:
                continue
            parts.append(g)
            d = prints[int(i)][1]
            s = d if s is None else min(s, d)
        area = unary_union(parts).area if parts else 0.0
        relief = _skirt.ring_relief_m(airport.dem.z, poly.exterior.coords) \
            if s is not None else math.inf
        if s is None or poly.area <= 0.0 or area < cover * poly.area or relief > s:
            kept.append((ref, poly))              # the refs never renumber:
            continue                              # two arms join on them
        lines.append(f"{ref} dropped (skirted): {poly.area:.0f} m2, "
                     f"{100.0 * area / poly.area:.0f} % covered by skirted "
                     f"placements, relief {relief:.2f} m <= skirt {s:.2f} m")
    return kept, dropped, lines
