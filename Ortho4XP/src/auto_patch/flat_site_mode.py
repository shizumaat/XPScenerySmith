"""FLAT-SITE mode (phase 2) — the DEM-prep SUBSTITUTION DECISION.

Spec: ``docs/specs/flat-site-mode-spec.md`` (2026-08-09, FROZEN) as
amended by ``docs/specs/auto-patch-v2/flat-site-datum-spec.md`` §6 (issue
#932, owner option B, 2026-10-18): the decision is the v2 detector's
(``auto_patch_v2/airport/flat_site_prep.py``), made HERE once per airport
on the raw raster and carried to the build as one record; v1's detector is
deleted.  This module asks it, per airport, whether DEM prep should
substitute a synthetic constant surface, and at what elevation and over
what footprint.  It writes NO raster: the blend itself lives beside the
feathering machinery it reuses
(``O4_Airport_Elevation_Insets.overlay_flat_site_insets``), so there is
exactly ONE inset-blend implementation in the tree.

THE ONE DESIGN IDEA (spec §1).  FLAT-SITE mode is a **DEM SOURCE
SUBSTITUTION, not a new solve path.**  When the detector returns
``flat_candidate`` — and only then — DEM prep manufactures a synthetic
CONSTANT inset at ``Z0`` (the CIFP threshold consensus) over the
detector's own ``(pavement ∪ boundary) ⊕ margin`` extent and feathers it
into the base raster with the code that already does exactly that at
every inset airport.  Everything downstream is blind to it and runs
against a truthful flat input.

WHAT THIS MODULE MAY AND MAY NOT TOUCH.  It CONSUMES the detector's
record — the verdict, ``z0_m`` and the region — and never its
classification internals or law (``law/flat_site.toml``).

ORDERING (spec §2.1).  The classification runs on the REAL surface: the
caller invokes this AFTER the airport smoothing and the cached-inset bake
and BEFORE anything consumes the raster, so S2 reads the honest DEM and
the substitution lands on top of it.  It runs on EVERY build — warm inset
cache or cold, insets or none — because it hangs off DEM ASSEMBLY and not
off any feature that may have nothing to do.

NO SHARED-CORPUS WRITE (spec §3.3).  The synthetic surface is derived
arithmetic, never data: it exists as an in-memory raster for the length
of one build and is never cached into ``Elevation_data`` or the inset
cache.  A cached synthetic raster would poison the real-DEM path and the
refresh ledger's meaning.
"""
from __future__ import annotations

import math
import os

import O4_UI_Utils as UI

from . import config as _config
from . import flat_site_relief as _relief

__all__ = [
    "flat_site_mode_enabled",
    "set_build_xplane_root",
    "build_xplane_root",
    "resolve_xplane_root",
    "cifp_runways",
    "flat_site_substitutions",
    "substituting_verdicts",
    "tile_icao_candidates",
    "extent_bounds_tile_degrees",
    "footprint_tile_degrees",
    # R8-1 — the claimed-object-placement cluster extents.
    "claimed_placements_by_icao",
    "cluster_placements_m",
    "claimed_placement_cluster_bounds",
    # R11-1/R11-2 — the cluster-refusal findings vocabulary.
    "CLUSTER_FINDING_TOO_FAR",
    "CLUSTER_FINDING_DATUM",
    "record_cluster_finding",
    # R21 — land-connected continuity.
    "CORE_INSET_KIND",
    "CLUSTER_INSET_KIND",
    "ISTHMUS_INSET_KIND",
    "island_continuity_regions",
    # #1885 — the same island test, for the shore-road hold.
    "airport_island",
    # #945 — the bake's water cut keeps the airport's own surfaces.
    "water_beside_site",
]

#: Local-metre projection constant — ``layout.R_EARTH``'s value, kept
#: here (as the detector keeps it) so this module stays importable
#: without the layout package.
_R_EARTH = 6378137.0

def flat_site_mode_enabled() -> bool:
    """The gate (spec §2.2).  ``O4_FLAT_SITE_MODE=0`` kills the mode."""
    return bool(getattr(_config, "FLAT_SITE_MODE", False))


def substituting_verdicts() -> frozenset:
    """The detector verdicts this mode substitutes on (spec §1).

    ``flat_candidate`` (measured) and ``flat_declared`` (the owner's
    declaration, detector spec v3) are EQUIVALENT here: same
    substitution, same Z0, which in both cases is read from the
    record's ``z0_m`` and never recomputed.  Every other verdict —
    ``not_flat``, ``lidar_credible``, ``no_data``, and any string a
    future detector adds — takes the normal path untouched.  That is
    an ALLOW-LIST on purpose: an unknown verdict must degrade to the
    real DEM, never to a substitution nobody specified.
    """
    from auto_patch_v2.airport.flat_site import FLAT_CANDIDATE, FLAT_DECLARED

    return frozenset((FLAT_CANDIDATE, FLAT_DECLARED))


# ──────────────────────────────────────────────────────────────────────
# Which airports DEM prep considers
# ──────────────────────────────────────────────────────────────────────
def tile_icao_candidates(dico_airports) -> list:
    """The 4-letter ICAO codes on this tile, sorted.

    ``dico_airports`` is the engine's own per-tile airport dictionary —
    the population the airport smoothing loops over.  Non-string keys are
    unnamed strips (``key_type`` ``repr_node``) and IATA / local_ref keys
    cannot name an apt.dat block; both are skipped.

    CORRECTED 2026-09-18 (spec ``insets-follow-patch-set-spec.md`` §B row
    16): this is no longer "the SAME population the real inset fetch loops
    over".  Since the inset set follows its own
    ``airport_elevation_insets`` mode, the fetched population is the dico
    keys THAT mode admits — under ``"ICAO"`` exactly this function's
    population, under ``"All"`` a superset, under ``"None"`` empty.  That
    is not a defect here: flat-site mode exists to serve airports that
    have NO inset, so running for one is its purpose, and flat-site
    substitution for an unpatched 4-letter airport is today's behaviour,
    untouched.
    """
    out = set()
    for key in (dico_airports or {}):
        if not isinstance(key, str):
            continue
        icao = key.strip().upper()
        if len(icao) == 4 and icao.isalpha():
            out.add(icao)
    return sorted(out)


def _dico_airports_from_cache(tile):
    """The tile's airport dictionary rebuilt from the CACHED OSM layer.

    The fallback for callers that hold no dictionary (the step-2 mesh
    raster-refresh path).  Network-free by construction: it runs only
    when the tile's ``airports`` OSM cache is already on disk, exactly
    as ``auto_patch.elevation._load_airport_dem`` does.  Returns ``{}``
    when the cache is absent.
    """
    import O4_File_Names as _FNAMES
    import O4_OSM_Utils as _OSM
    import O4_Vector_Map as _VMAP

    tile_lat = int(math.floor(tile.lat))
    tile_lon = int(math.floor(tile.lon))
    cache = _FNAMES.osm_cached(tile_lat, tile_lon, "airports")
    if not os.path.isfile(cache):
        return {}
    layer = _OSM.OSM_layer()
    _OSM.OSM_queries_to_OSM_layer(
        _VMAP.AIRPORTS_QUERIES, layer, tile_lat, tile_lon, ["all"],
        cached_suffix="airports")
    return _VMAP.build_airports_dico(tile, layer)


#: THE BUILD'S OWN X-PLANE ROOT, set once by
#: ``pipeline.build_airport_pavement`` before anything can compose a DEM.
#:
#: WHY IT IS BUILD-SCOPED AND NOT A PARAMETER (measured 2026-08-09, the
#: OTHH acceptance build that substituted NOTHING).  DEM prep is entered
#: from SEVERAL call sites — ``elevation._compute_elevations`` reaches
#: ``_load_airport_dem(tile_centre)`` BEFORE the per-surface solver does,
#: and ``finalize`` / ``verification`` have their own calls — and
#: ``elevation._DEM_CACHE`` memoises the composed tile DEM per process.
#: So whichever caller composes FIRST decides the surface for the whole
#: build, and a root threaded through one call site only is a root the
#: first caller does not have: the classification bailed with "no
#: X-Plane root resolved", the cache froze the real surface, and every
#: later call — including the one that DID carry the root — got the
#: memoised, unsubstituted DEM back.  A build-scoped value cannot be
#: raced by call order.
_BUILD_XPLANE_ROOT: str | None = None


def set_build_xplane_root(xplane_root: str | None) -> None:
    """Record the install this build reads CIFP and apt.dat under."""
    global _BUILD_XPLANE_ROOT
    _BUILD_XPLANE_ROOT = str(xplane_root) if xplane_root else None


def build_xplane_root() -> str | None:
    """The root :func:`set_build_xplane_root` recorded, if any."""
    return _BUILD_XPLANE_ROOT


def _resolve_xplane_root() -> str | None:
    """The X-Plane root DEM prep should read CIFP and apt.dat under.

    The BUILD's own root first (see :data:`_BUILD_XPLANE_ROOT` — a
    dev/lane config ships both CIFP keys empty, so the config chain
    alone silently disables the whole mode outside production), then the
    same resolution ``O4_Vector_Map.run_auto_patch_generation`` uses for
    the auto-patch pass: the configured CIFP directory, then the Custom
    Scenery directory's parent — so DEM prep and the patch generator
    read one install.
    """
    if _BUILD_XPLANE_ROOT:
        return _BUILD_XPLANE_ROOT
    try:
        import O4_Config_Utils as _CFG
    except Exception:                                # pragma: no cover
        return None
    from auto_patch_v2.airport.cifp import xplane_root_from_config

    return xplane_root_from_config(_CFG)


# ──────────────────────────────────────────────────────────────────────
# The extent, in the frame the inset bake speaks
# ──────────────────────────────────────────────────────────────────────
def footprint_tile_degrees(extent_m, anchor, tile_lat: int, tile_lon: int):
    """The extent itself — not its box — as a TILE-RELATIVE degree geometry.

    The inverse of the projection ``layout._projection(anchor)`` applies,
    expressed in the frame ``O4_DEM_Utils.DEM``'s ``x0..x1`` / ``y0..y1``
    use — degrees measured from the tile's SW corner, the frame the inset
    bake's window arithmetic reads.  Owner RULINGS 2026-10-20ag (#1144):
    the plateau follows the airport's boundary, never a box, so the bake
    takes this polygon and feathers from its own edge.

    Returns ``None`` when the extent is empty.
    """
    if extent_m is None or extent_m.is_empty:
        return None
    from shapely.ops import transform

    lat0, lon0 = float(anchor[0]), float(anchor[1])
    cos0 = math.cos(math.radians(lat0))
    if abs(cos0) < 1e-9:                             # pragma: no cover
        return None

    def _to_tile(x_m, y_m, z=None):
        import numpy

        x_m = numpy.asarray(x_m, dtype=float)
        y_m = numpy.asarray(y_m, dtype=float)
        return (lon0 + numpy.degrees(x_m / (_R_EARTH * cos0)) - tile_lon,
                lat0 + numpy.degrees(y_m / _R_EARTH) - tile_lat)

    out = transform(_to_tile, extent_m)
    return None if out.is_empty else out


def extent_bounds_tile_degrees(extent_m, anchor, tile_lat: int,
                               tile_lon: int):
    """The extent's bounding box as ``(x0, y0, x1, y1)`` TILE-RELATIVE degrees
    — :func:`footprint_tile_degrees`'s bounds (the projection is separable,
    so the box of the projected polygon is the projected box).  The box is
    what the provenance stamps and the bake's window reads; the plateau
    itself is the footprint (#1144).  ``None`` when the extent is empty.
    """
    footprint = footprint_tile_degrees(extent_m, anchor, tile_lat, tile_lon)
    return None if footprint is None else tuple(
        float(v) for v in footprint.bounds)


# ──────────────────────────────────────────────────────────────────────
# R8-1 — THE FLAT EXTENT COVERS THE AIRPORT'S CLAIMED OBJECT PLACEMENTS
# (docs/specs/round8-vhhh-closeout-spec.md R8-1, owner in-sim VHHH)
# ──────────────────────────────────────────────────────────────────────
# THE DEFECT.  VHHH's HZMB reclamation carries 121+ pack object placements
# and NO apt.dat or OSM claim of its own, so the apt.dat-derived extent
# (:func:`flat_site.extent_from_apt`) ends 894 m short of it — leaving a
# measured 7.32 m step at the reclamation's edge, in a scene the CIFP
# thresholds say is flat.
#
# THE LAW.  The flat-site substitution ALSO covers the airport's CLAIMED
# object placements.  The placements are CLUSTERED and each cluster gets
# its OWN ``_ConstantInset`` (its hull ⊕ the flat margin) — never one
# grown bbox.  That distinction is the whole point: the measured 450 m
# open channel between the airport and the island (lon 113.945-113.948)
# must stay SEA, and a single bbox spanning both would flatten it to Z0.
#
# WHOSE PLACEMENTS.  Ownership is ``post_mesh.worklist_claim_assigner``'s
# answer, over the driver's OWN worklist entries
# (``driver._object_anchor_worklist_entries`` + ``_airport_claim_lonlat``,
# on the CIFP runways the driver claims with) — the same partition Phase
# 2 re-anchors objects under.  A second ownership rule here would put DEM
# prep and the object re-anchor on two different populations, which is
# exactly how this repo has been burned before.  Positions come from
# ``dsf_reader.read_dsf_object_placement_positions``, already sidecar-
# cached per (pack, DSF) by the driver's own scan.

#: Placements within this distance of each other are ONE cluster (spec
#: R8-1: "simple distance join (placements within ~300 m merge)").
OBJECT_CLUSTER_JOIN_M = 300.0

#: Clusters smaller than this are ignored — streetlight strays, not a
#: reclamation (spec R8-1: "clusters with < 5 placements ignored").
OBJECT_CLUSTER_MIN_PLACEMENTS = 5


def resolve_xplane_root() -> str | None:
    """The public name of :func:`_resolve_xplane_root` (#2089: the inset
    threshold correction reads the same install)."""
    return _resolve_xplane_root()


def cifp_runways(xplane_root: str, icao: str) -> dict:
    """The public name of :func:`_cifp_runways` (#2089)."""
    return _cifp_runways(xplane_root, icao)


def _cifp_runways(xplane_root: str, icao: str) -> dict:
    """The CIFP runway records for ``icao`` — the DRIVER's own dict.

    ``build_support._find_cifp_path`` → ``airport.cifp.read_threshold_dicts`` is
    the pair ``driver.run_auto_patch_generation`` builds its worklist
    claim from, and the pair the detector already reads elevations
    through, so the claim geometry computed here is the claim geometry
    Phase 2 partitions with.  ``{}`` when no CIFP file exists.
    """
    from auto_patch_v2.airport.cifp import read_threshold_dicts

    from .build_support import _find_cifp_path

    try:
        path = _find_cifp_path(xplane_root, icao)
        if not path:
            return {}
        return read_threshold_dicts(path)
    except Exception:                                    # pragma: no cover
        return {}


def claimed_placements_by_icao(icaos, xplane_root: str, tile_lat: int,
                               tile_lon: int, fallback_out=None) -> dict:
    """``{icao: [(longitude, latitude), ...]}`` — every DSF object
    placement on this tile, partitioned by the airport that CLAIMS it.

    One pass over the tile's enabled airport packs, shared by every
    airport (the driver's ``scan_cache`` memo, for the same reason: a
    heavy install re-enumerates thousands of Custom Scenery directories
    otherwise).  Airports with no CIFP runways, no associated DSF and no
    pack contribute nothing and appear with no key.

    R11-1 (AMENDED 2026-08-11) — HOW a placement was claimed is RECORDED,
    not a filter.  ``post_mesh.worklist_claim_assigner`` never drops a
    point for want of an owner: an unclaimed point falls to the nearest
    airport holding an entry for that DSF, and a DSF with a single entry
    answers that entry outright.  Those fallbacks are right for object
    ANCHORING and they are not, by themselves, evidence about TERRAIN —
    so a fallback-claimed placement still clusters, but its cluster must
    clear BOTH guards (the distance bound here and the feather-datum
    check at the bake) before it moves any ground.  VHHH's HZMB island
    is fallback-claimed, ~1 km out and datum-consistent, and survives;
    KFLV reached ~19 km with a −64.5 m datum offset to lay twelve
    constant 234.24 m insets over KMCI's real ~300 m terrain, and dies
    on either guard alone.

    ``fallback_out`` (optional): a dict filled with
    ``{icao: [(longitude, latitude), ...]}`` — the placements that
    arrived by FALLBACK rather than containment, so the caller can say
    which claims a cluster rests on.  The per-DSF counts are reported
    here either way.

    Returns ``{}`` when nothing on the tile places objects.
    """
    from .driver import _airport_claim_lonlat, _object_anchor_worklist_entries
    from .dsf_reader import read_dsf_object_placement_positions
    from .post_mesh import CLAIM_CONTAINMENT, worklist_claim_assigner

    scan_cache: dict = {}
    seen_dsf_paths: set = set()
    entries: list = []
    for icao in icaos:
        runways = _cifp_runways(xplane_root, icao)
        if not runways:
            continue
        try:
            entries.extend(_object_anchor_worklist_entries(
                icao, xplane_root, runways, tile_lat, tile_lon,
                seen_dsf_paths, scan_cache,
                claim=_airport_claim_lonlat(runways)))
        except Exception as error:
            # A silently dropped owner is how a distant airport wins a
            # pack: it leaves the assigner's candidate set, and the
            # fallback awards its ground to whoever is left.  The
            # ``continue`` stands (one broken airport must not take DEM
            # prep down); the silence does not.
            UI.vprint(1, "   [flat-site] claim-entry for %s dropped (%s: %s)"
                         " — its placements can only fall to OTHER airports."
                      % (icao, type(error).__name__, error))
            continue
    if not entries:
        return {}

    assign = worklist_claim_assigner(entries)
    positions_by_dsf = scan_cache.setdefault("positions", {})
    out: dict = {}
    fallback: dict = {}
    scanned: set = set()
    for entry in entries:
        dsf_path = entry.get("dsf_path")
        if not dsf_path or dsf_path in scanned:
            continue
        scanned.add(dsf_path)
        positions = positions_by_dsf.get(dsf_path)
        if positions is None:
            positions = read_dsf_object_placement_positions(
                dsf_path, entry.get("pack_root"))
            positions_by_dsf[dsf_path] = positions
        for longitude, latitude in (positions or ()):
            owner, mode = assign(dsf_path, latitude, longitude,
                                 with_mode=True)
            if not owner:
                continue
            out.setdefault(owner, []).append((longitude, latitude))
            if mode == CLAIM_CONTAINMENT:
                continue
            if fallback_out is not None:
                fallback_out.setdefault(owner, []).append(
                    (longitude, latitude))
            key = (owner, os.path.basename(dsf_path), mode)
            fallback[key] = fallback.get(key, 0) + 1
    for (owner, dsf_name, mode), count in sorted(fallback.items()):
        UI.vprint(1, "   [flat-site] %s: %d placement(s) in %s reached it by "
                     "the %s FALLBACK, not by containment — anchored there; "
                     "they extend the flat surface only where their cluster "
                     "clears BOTH guards (within %.2f km of the apt.dat "
                     "extent AND the feather-datum check)."
                  % (owner, count, dsf_name, mode,
                     _config.FLAT_SITE_CLUSTER_MAX_KM))
    return out


def cluster_placements_m(points_m, join_m: float | None = None,
                         min_placements: int | None = None) -> list:
    """Single-linkage distance join over LOCAL-METRE points.

    Returns a list of clusters, each a list of ``(x, y)`` points, sorted
    largest first; clusters holding fewer than ``min_placements`` members
    are dropped.  The join is deliberately the simplest thing the spec
    names — two placements within ``join_m`` are the same structure —
    and it is single-linkage, so a chain of placements along a bridge
    deck stays ONE cluster instead of fragmenting per span.

    A uniform grid of ``join_m`` cells bounds the pair tests to the 3x3
    neighbourhood (5,708 placements fall to VHHH; the naive all-pairs
    form is 16 M distance tests inside DEM prep).
    """
    import numpy

    if join_m is None:
        join_m = OBJECT_CLUSTER_JOIN_M
    if min_placements is None:
        min_placements = OBJECT_CLUSTER_MIN_PLACEMENTS
    points = [(float(x), float(y)) for x, y in (points_m or ())]
    count = len(points)
    if count < max(1, int(min_placements)):
        return []

    parent = list(range(count))

    def _find(node: int) -> int:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def _union(a: int, b: int) -> None:
        root_a, root_b = _find(a), _find(b)
        if root_a != root_b:
            parent[root_b] = root_a

    cell = float(join_m)
    grid: dict = {}
    for index, (x, y) in enumerate(points):
        grid.setdefault(
            (int(math.floor(x / cell)), int(math.floor(y / cell))),
            []).append(index)

    xs = numpy.array([p[0] for p in points], dtype=float)
    ys = numpy.array([p[1] for p in points], dtype=float)
    join_squared = float(join_m) * float(join_m)
    for (cell_x, cell_y), members in grid.items():
        neighbourhood: list = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                neighbourhood.extend(
                    grid.get((cell_x + dx, cell_y + dy), ()))
        if len(neighbourhood) < 2:
            continue
        candidates = numpy.array(neighbourhood, dtype=int)
        for index in members:
            dx_v = xs[candidates] - xs[index]
            dy_v = ys[candidates] - ys[index]
            near = candidates[(dx_v * dx_v + dy_v * dy_v) <= join_squared]
            for other in near.tolist():
                if other != index:
                    _union(index, int(other))

    grouped: dict = {}
    for index in range(count):
        grouped.setdefault(_find(index), []).append(points[index])
    clusters = [members for members in grouped.values()
                if len(members) >= int(min_placements)]
    clusters.sort(key=len, reverse=True)
    return clusters


#: R11-1 — a cluster centroid further from the claiming airport's own
#: apt.dat extent than ``config.FLAT_SITE_CLUSTER_MAX_KM``.
CLUSTER_FINDING_TOO_FAR = "cluster_beyond_max_km"

#: R11-2 — a cluster inset whose feather ring disagrees with the base DEM
#: by more than the datum threshold.  Raised where the bake measures it
#: (``O4_Airport_Elevation_Insets.overlay_flat_site_insets``), recorded
#: through the same helper so both refusals count in ONE place.
CLUSTER_FINDING_DATUM = "cluster_datum_offset"


def record_cluster_finding(substitution: dict, kind: str, **fields) -> dict:
    """Append one REFUSED-cluster finding to a substitution entry.

    Findings live on the substitution itself (key ``cluster_findings``,
    always present once anything is measured) because that dict is what
    the bake stamps into the DEM's ``synthetic_flat_site`` provenance —
    a refusal nobody can read afterwards is a silent drop, which is the
    class this round exists to end.  Returns the finding.
    """
    finding = dict(fields)
    finding["kind"] = kind
    substitution.setdefault("cluster_findings", []).append(finding)
    return finding


def claimed_placement_cluster_bounds(placements_ll, anchor, tile_lat: int,
                                     tile_lon: int,
                                     margin_m: float | None = None,
                                     inside=None,
                                     max_km: float | None = None,
                                     findings=None,
                                     fallback_ll=None) -> list:
    """One ``(x0, y0, x1, y1)`` tile-degree box PER CLUSTER of claimed
    placements — the R8-1 substitution footprints.

    ``placements_ll`` are ``(longitude, latitude)``; ``anchor`` is the
    airport's ``layout._airport_anchor``.  Each cluster's box is its
    convex hull dilated by the flat-site margin (``margin_m``, default
    ``config.FLAT_SITE_MARGIN_M`` — the SAME margin
    ``flat_site.extent_from_apt`` gives the airport itself), taken
    through :func:`extent_bounds_tile_degrees` so both footprints are
    built by ONE projection in ONE frame.

    ``inside`` is the airport's own extent (local metres) when it has
    one: a cluster whose hull already lies inside it adds nothing and is
    dropped, so the common case (every placement on the apron) emits
    exactly the insets it emitted before this law.

    R11-1 DISTANCE BOUND.  With an ``inside`` extent to measure from, a
    cluster whose CENTROID stands further than ``max_km`` (default
    ``config.FLAT_SITE_CLUSTER_MAX_KM``) from it is refused and its
    measured distance recorded in ``findings`` (a list the caller owns).
    This is the FIRST of the two guards a fallback-claimed cluster must
    clear (the feather-datum check at the bake is the second): HZMB, the
    case R8-1 was written for, is ~1 km outside VHHH's extent, and KFLV
    reached 19 km to flatten KMCI.  With no extent there is nothing to
    measure from and no bound is applied.

    ``fallback_ll`` (optional): the subset of ``placements_ll`` that
    reached this airport by FALLBACK rather than containment.  Each
    emitted cluster and each finding then carries
    ``fallback_placements`` — the count of its members claimed that way,
    so a log line can say which claims the cluster rests on.

    ONE BOX PER CLUSTER, never their union: the union's bbox would span
    the open water between an airport and an offshore reclamation and
    flatten it to Z0.
    """
    from shapely.geometry import MultiPoint, Point

    from .build_support import _projection

    if margin_m is None:
        margin_m = _config.FLAT_SITE_MARGIN_M
    if max_km is None:
        max_km = _config.FLAT_SITE_CLUSTER_MAX_KM
    to_metres = _projection(anchor)
    fallback_set = {(float(longitude), float(latitude))
                    for longitude, latitude in (fallback_ll or ())}
    points_m = []
    fallback_m: set = set()
    for longitude, latitude in (placements_ll or ()):
        try:
            point = to_metres(float(longitude), float(latitude))
        except Exception:                                # pragma: no cover
            continue
        points_m.append(point)
        if (float(longitude), float(latitude)) in fallback_set:
            # ONE projection for both roles: the origin mark travels in
            # the metre frame the clustering works in, never through a
            # second conversion that could round differently.
            fallback_m.add(point)
    out: list = []
    for cluster in cluster_placements_m(points_m):
        from_fallback = sum(1 for point in cluster if point in fallback_m)
        try:
            hull = MultiPoint(cluster).convex_hull.buffer(float(margin_m))
        except Exception:                                # pragma: no cover
            continue
        if hull is None or hull.is_empty:
            continue
        if inside is not None and not inside.is_empty:
            try:
                if inside.covers(hull):
                    continue
            except Exception:                            # pragma: no cover
                pass
            centroid = Point(
                sum(x for x, _y in cluster) / len(cluster),
                sum(y for _x, y in cluster) / len(cluster))
            try:
                distance_km = float(centroid.distance(inside)) / 1000.0
            except Exception:                            # pragma: no cover
                distance_km = None
            if distance_km is not None and distance_km > float(max_km):
                if findings is not None:
                    findings.append({
                        "kind": CLUSTER_FINDING_TOO_FAR,
                        "placements": len(cluster),
                        "fallback_placements": from_fallback,
                        "distance_km": round(distance_km, 3),
                        "max_km": float(max_km),
                        "extent_area_km2": round(hull.area / 1e6, 4),
                    })
                continue
        footprint = footprint_tile_degrees(hull, anchor, tile_lat, tile_lon)
        if footprint is not None:
            out.append({
                "extent_deg": tuple(float(v) for v in footprint.bounds),
                # #1144: the hull itself — the plateau the bake stamps.
                "footprint_deg": footprint,
                "placements": len(cluster),
                "fallback_placements": from_fallback,
                "extent_area_km2": round(hull.area / 1e6, 4),
            })
    return out


# ──────────────────────────────────────────────────────────────────────
# The decision
# ──────────────────────────────────────────────────────────────────────
def _tile_water(tile):
    """``(sea, inland)`` of the tile's CACHED water — the same reading
    :func:`water_cutout` unions (``O4_Vector_Map.cached_tile_water``; never
    a download), or ``(None, None)``."""
    try:
        import O4_Vector_Map as VMAP

        return VMAP.cached_tile_water(tile)
    except Exception as error:                           # pragma: no cover
        UI.vprint(1, "   [flat-site] water witness unavailable (%s: %s)."
                  % (type(error).__name__, error))
        return None, None


#: Set while DEM prep composes an airport's ORIGIN tile to read its
#: decision (:func:`_origin_tile_decision`): that composition decides
#: every airport on its own raster, as the origin's own build does, and
#: never reaches across a seam again.
_COMPOSING_ORIGIN = False


def _origin_cell(site) -> tuple[int, int]:
    lat, lon = site.frame.origin
    return int(math.floor(lat)), int(math.floor(lon))


def _origin_tile_decision(icao, site, tile_lat, tile_lon, xplane_root,
                          cache):
    """ONE DECISION PER AIRPORT, ACROSS ITS TILES (#2219).  The build reads
    the decision of the tile its frame ORIGIN lies in
    (``ProductionDem.flat_site_decision``); a neighbour tile the site
    reaches decided on its own part of the raster, where the origin's
    inset source reads ``unknown`` (``no_data``) or the part's relief
    reads otherwise — so the plateau ended at the seam (TFFF on FABDEM:
    Z0 3.658 m west of -61, the raw 0.92 m east, a 2.74 m runway step
    the verify rejected).  On a NON-origin tile the origin's record is
    the decision: the origin tile composed from disk (never a fetch,
    never a write — ``compose_tile_dem_from_disk(write_alt_file=False)``)
    decides it exactly as its own build does.  ``None`` on the origin
    tile itself, inside that composition, or when the origin cannot be
    composed (no base raster: today's per-tile decision stands).
    ``cache`` holds each origin's decisions for one tile's pass."""
    global _COMPOSING_ORIGIN
    cell = _origin_cell(site)
    if _COMPOSING_ORIGIN or cell == (int(tile_lat), int(tile_lon)):
        return None
    if cell not in cache:
        cache[cell] = None
        try:
            import O4_Config_Utils as CFG
            import O4_File_Names as FNAMES
            import O4_Vector_Map as VMAP
            from elevation_access import base_fallback

            origin = CFG.Tile(cell[0], cell[1], "")
            origin.read_from_config()
            origin.auto_patch_xplane_root = xplane_root
            from auto_patch_v2.airport.dem_production import frame_state

            state, _problems = frame_state(FNAMES.Elevation_dir, FNAMES.OSM_dir,
                                           cell[0], cell[1], icao)
            if not (state.get("base_raster_present")
                    and state.get("airports_layer_present")):
                raise FileNotFoundError("its base raster or airports layer "
                                        "is not on disk")
            _COMPOSING_ORIGIN = True
            try:
                with base_fallback.cached_reads_only():
                    odem = VMAP.compose_tile_dem_from_disk(
                        origin, _dico_airports_from_cache(origin),
                        write_alt_file=False)
            finally:
                _COMPOSING_ORIGIN = False
            cache[cell] = dict(getattr(odem, "flat_site_decisions", None) or {})
        except Exception as error:
            UI.vprint(1, "   [flat-site] origin tile %+03d%+04d not composed "
                         "(%s: %s) — each tile decides its own part."
                      % (cell[0], cell[1], type(error).__name__, error))
    rec = (cache[cell] or {}).get(icao)
    return dict(rec) if isinstance(rec, dict) else None


def _decide_airport(icao, xplane_root, dem, tile_lat, tile_lon, water,
                    origin_decisions=None):
    """``(record, inputs)`` for one airport — the v2 detector on DEM prep's
    raw raster (``auto_patch_v2/airport/flat_site_prep.py``), or the
    decision of the airport's origin tile when that is another tile
    (:func:`_origin_tile_decision`); ``(None, None)`` when the airport has
    no apt.dat this install can read."""
    if origin_decisions is None:
        origin_decisions = {}
    from auto_patch_v2.airport import flat_site as _v2flat
    from auto_patch_v2.airport import flat_site_prep as _prep
    from auto_patch_v2.law import Law
    from auto_patch_v2.law.tables import flat_declared

    from .build_support import _find_cifp_path

    law = Law.for_airport(icao)
    cifp_path = _find_cifp_path(xplane_root, icao)
    if not cifp_path and flat_declared(law, icao) is None:
        # No CIFP threshold and no declaration: the detector can only say
        # ``no_data`` — skip the apt.dat read (a busy tile names dozens of
        # such fields).  No record: the build measures the same no_data.
        return None, None
    try:
        site = _prep.site_inputs(icao, xplane_root, cifp_path, law)
    except (FileNotFoundError, ValueError):
        return None, None
    import O4_File_Names as FNAMES

    # #1208: the pack's draped pavement pages are pavement too (read from
    # the pack's cached DSF text dump, only at a substituting site).
    # #2091: the dump is made HERE when the cache has none (the patch build
    # makes it only after DEM prep; the storage cleanup removes it).
    def _pages_dump() -> None:
        if site.pack_root:
            from .engine_v2 import fresh_dumps
            fresh_dumps([site.pack_root], tile_lat, tile_lon)
    record = _prep.decide(site, dem, tile_lat, tile_lon, water, law,
                          out=lambda line: UI.vprint(1, line),
                          mod_cache_root=FNAMES.airport_mod_cache_root(),
                          xplane_root=xplane_root, make_pages_dump=_pages_dump)
    UI.vprint(1, _v2flat.log_line(icao, _v2flat.from_record(record)))
    if (record.get("signals") or {}).get("s1_pass") is False:
        # S1 (the CIFP thresholds' spread) reads no raster: it fails on
        # every tile alike, so no tile substitutes — nothing to compose.
        return record, site
    origin = _origin_tile_decision(icao, site, tile_lat, tile_lon,
                                   xplane_root, origin_decisions)
    if origin is not None:
        UI.vprint(1, "   [flat-site] %s: decided on its origin tile %+03d%+04d "
                     "(read from disk) — %s, applied here unchanged (this "
                     "tile's own part read %s)"
                  % (icao, *_origin_cell(site), origin.get("verdict"),
                     record.get("verdict")))
        return origin, site
    return record, site

def _region_bounds_deg(record, tile_lat: int, tile_lon: int):
    """The region's bounding box as tile-relative degrees ``(x0, y0, x1,
    y1)`` (the frame :func:`extent_bounds_tile_degrees` speaks), or
    ``None`` with no region."""
    pts = [pt for outer, _holes in (record.get("region_ll") or ())
           for pt in outer]
    if not pts:
        return None
    lons = [float(p[0]) for p in pts]
    lats = [float(p[1]) for p in pts]
    return (min(lons) - tile_lon, min(lats) - tile_lat,
            max(lons) - tile_lon, max(lats) - tile_lat)


def _region_local_m(record, anchor):
    """The region as ONE geometry in ``build_support._projection(anchor)``
    metres — the frame the R8-1 cluster code measures in."""
    from shapely.geometry import MultiPolygon, Polygon

    from .build_support import _projection

    to_m = _projection(anchor)
    polys = []
    for outer, holes in (record.get("region_ll") or ()):
        ring = [to_m(float(lo), float(la)) for lo, la in outer]
        if len(ring) < 3:
            continue
        polys.append(Polygon(ring, [[to_m(float(lo), float(la)) for lo, la in h]
                                    for h in holes if len(h) >= 3]))
    if not polys:
        return None
    geom = polys[0] if len(polys) == 1 else MultiPolygon(polys)
    return geom if geom.is_valid else geom.buffer(0)


def flat_site_substitutions(tile, dico_airports=None,
                            xplane_root: str | None = None,
                            decisions_out: dict | None = None) -> list:
    """Every flat-site substitution this tile's DEM should carry.

    One entry per airport the v2 detector calls ``flat_candidate`` or
    ``flat_declared`` (:func:`substituting_verdicts`)::

        {"icao", "verdict", "z0_m", "extent_deg": (x0, y0, x1, y1),
         "footprint_deg",
         "extent_area_km2", "object_clusters", "cluster_findings",
         "record": <the decision record>}

    ``extent_deg`` is the tile-relative bounding box of the record's
    region (pavement ∪ runways ∪ boundary ⊕ margin, minus water);
    ``footprint_deg`` is the plateau itself (#1144): the record's
    ``footprint_ll`` (that union ⊕ margin, before the water cut — the bake
    cuts its own), and each cluster carries its hull's.
    ``decisions_out`` (optional) is filled with ``{ICAO: record}`` for
    EVERY airport decided — substituting or not — the ONE decision the
    build reads (issue #932).  Returns ``[]`` — and reads nothing beyond
    the gate — when the mode is off.
    """
    if not flat_site_mode_enabled():
        return []
    dem = getattr(tile, "dem", None)
    if dem is None or getattr(dem, "alt_dem", None) is None:
        return []

    if xplane_root is None:
        # The install THIS build was handed (recorded on the Tile by
        # ``elevation._load_airport_dem``) wins over the engine config:
        # a dev/lane config ships both CIFP keys empty.
        xplane_root = (getattr(tile, "auto_patch_xplane_root", None)
                       or _resolve_xplane_root())
    if not xplane_root:
        UI.vprint(1, "   [flat-site] mode ON but no X-Plane root resolved "
                     "(no cifp_data_path, no custom_scenery_dir) — no "
                     "airport classified, DEM prep unchanged.")
        return []

    if not dico_airports:
        dico_airports = _dico_airports_from_cache(tile)
    icaos = tile_icao_candidates(dico_airports)
    if not icaos:
        return []

    from auto_patch_v2.airport.dem_production import TileWater

    tile_lat = int(math.floor(tile.lat))
    tile_lon = int(math.floor(tile.lon))
    sea, inland = _tile_water(tile)
    water = TileWater(tile_lat, tile_lon, sea, inland)
    accepted = substituting_verdicts()
    out = []
    # R8-1: the anchor + extent of every airport that SUBSTITUTES, kept
    # for the claimed-object-placement clustering after the loop.
    anchor_by_icao: dict = {}
    extent_by_icao: dict = {}
    # #2219: one composition per origin; none for an origin the composing
    # build already decided (#2321, ``ProductionDem._compose``)
    origin_decisions: dict = dict(
        getattr(tile, "flat_site_origin_decisions", None) or {})
    for icao in icaos:
        record, _site = _decide_airport(icao, xplane_root, dem, tile_lat,
                                        tile_lon, water, origin_decisions)
        if record is None:
            continue
        if decisions_out is not None:
            decisions_out[icao] = record
        if record.get("verdict") not in accepted:
            continue
        bounds = _region_bounds_deg(record, tile_lat, tile_lon)
        # Z0 comes from the RECORD, never recomputed here.
        if bounds is None or record.get("z0_m") is None:
            record["plateau"] = "no region or no Z0"
            continue
        anchor = tuple(float(v) for v in record["origin"])
        extent_m = _region_local_m(record, anchor)
        anchor_by_icao[icao] = anchor
        extent_by_icao[icao] = extent_m
        out.append({
            "icao": icao,
            "verdict": record.get("verdict"),
            "z0_m": float(record["z0_m"]),
            "extent_deg": bounds,
            # #1144 (RULINGS 2026-10-20ag): pavement ∪ runways ∪ boundary
            # ⊕ margin is the plateau's footprint (the bake cuts the
            # water); ``extent_deg`` is only the region's box.
            "footprint_deg": _relief.site_geometry_tile_degrees(
                record, tile_lat, tile_lon, key="footprint_ll")
            or _relief.site_geometry_tile_degrees(
                record, tile_lat, tile_lon, key="region_ll"),
            "extent_area_km2": round(
                float((record.get("signals") or {}).get("region_area_m2")
                      or 0.0) / 1e6, 4),
            # R8-1: filled in below — one entry per CLAIMED-PLACEMENT
            # cluster outside the extent.  Always present (an empty list
            # is "measured, none"), never absent.
            "object_clusters": [],
            # R11-1/R11-2: the clusters this airport was REFUSED, with
            # the number that refused them.  Same rule.
            "cluster_findings": [],
            "record": record,
        })
    _attach_claimed_object_clusters(
        out, icaos, anchor_by_icao, extent_by_icao,
        xplane_root, tile_lat, tile_lon)
    return out


#: THE WATER CUT-OUT (owner RULINGS 2026-09-09m; mechanism 09o (2)).
#: The synthetic flat-site inset is a constant-Z0 BBOX, and at a coastal
#: airport that bbox covers water: measured at OTHH on the owner's
#: 1.0.297 build, ``Data+25+051.alt`` reads Z0 3.962 m over 80.7 % of the
#: airport bbox INCLUDING the canal and ~1 km of open sea, which is the
#: plateau the owner saw ("water being lifted up to terrain level").
#: A flat site's Z0 is the datum of its PAVEMENT; it was never a claim
#: about the sea beside it.  So the water is cut out of the raster:
#: nodata there, which is exactly what ``_bake_one_inset`` already means
#: by "the base keeps its value", with a hard mask edge at the shoreline
#: — the vertical sea wall a reclaimed edge is ruled to have (R17b-2),
#: never a beach ramp.
def water_cutout(tile):
    """The tile's WATER as one tile-relative geometry, or ``None``.

    ``O4_Vector_Map.cached_tile_water`` is the ONE reader (sea from the
    coastline partition, inland from the cached ``water`` layer — the
    layers the mesh's own masks are built from); it never downloads, so
    a tile with no cache on disk answers ``None`` and the bake is the
    pre-change constant bbox.  Memoised on the tile.
    """
    cached = getattr(tile, "_flat_site_water_cutout", "unset")
    if cached != "unset":
        return cached
    out = None
    try:
        import O4_Vector_Map as VMAP
        from shapely.ops import unary_union

        sea, inland = VMAP.cached_tile_water(tile)
        parts = [g for g in (sea, inland) if g is not None and not g.is_empty]
        if parts:
            union = unary_union(parts)
            out = None if union.is_empty else union
    except Exception as error:                           # pragma: no cover
        UI.vprint(1, "   [flat-site] water cut-out unavailable (%s: %s) — the "
                     "synthetic inset covers its whole bbox."
                  % (type(error).__name__, error))
        out = None
    try:
        tile._flat_site_water_cutout = out
    except Exception:                                    # pragma: no cover
        pass
    return out


def water_beside_site(water, record, tile_lat: int, tile_lon: int):
    """``water`` minus the airport's own datum region — the water the bake
    may cut out of THIS airport's Z0 raster (issue #945).

    The decision record's ``region_ll`` is already water-cut with the
    airport's OWN surfaces kept as land (§37 (11) (4), ``flat_site_prep``):
    a taxiway on a viaduct over open water is pavement, never sea.  The
    bake used to cut the raw tile water instead, so the Z0 raster had a
    hole under every such pavement and the solve read the SEA floor there
    (VMMC's apron-to-runway bridges: DEM 1.76 m under a 6.10 m deck, the
    paved edges pulled 0.5-1.1 m below their centreline).  Both frames are
    tile-relative degrees.  ``water`` comes back unchanged when the record
    carries no region or the difference cannot be formed.
    """
    if water is None or water.is_empty:
        return water
    region = _relief.site_geometry_tile_degrees(record, tile_lat, tile_lon,
                                                key="region_ll")
    if region is None:
        return water
    try:
        return water.difference(region)
    except Exception:                                    # pragma: no cover
        return water


def _attach_claimed_object_clusters(substitutions, icaos, anchor_by_icao,
                                    extent_by_icao, xplane_root: str,
                                    tile_lat: int, tile_lon: int) -> None:
    """R8-1: give each substitution its claimed-placement cluster boxes.

    Runs ONLY when something substitutes — the tile-wide pack scan is the
    expensive half, and an airport nobody flattens has nothing to cover.
    Never takes DEM prep down: on any failure the substitutions keep the
    apt.dat extent they already carry (the pre-change behaviour) and the
    reason is printed, because a silently-skipped extension is a 7.32 m
    step nobody can attribute.
    """
    if not substitutions:
        return
    fallback_by_icao: dict = {}
    try:
        placements_by_icao = claimed_placements_by_icao(
            icaos, xplane_root, tile_lat, tile_lon,
            fallback_out=fallback_by_icao)
    except Exception as error:
        UI.vprint(1, "   [flat-site] claimed-placement scan FAILED (%s: %s)"
                     " — extents cover the apt.dat footprint only."
                     % (type(error).__name__, error))
        return
    if not placements_by_icao:
        return
    for substitution in substitutions:
        icao = substitution["icao"]
        placements = placements_by_icao.get(icao) or []
        if not placements:
            continue
        findings = substitution.setdefault("cluster_findings", [])
        try:
            clusters = claimed_placement_cluster_bounds(
                placements, anchor_by_icao[icao], tile_lat, tile_lon,
                inside=extent_by_icao.get(icao), findings=findings,
                fallback_ll=fallback_by_icao.get(icao))
        except Exception as error:                       # pragma: no cover
            UI.vprint(1, "   [flat-site] %s: claimed-placement clustering "
                         "FAILED (%s: %s) — apt.dat extent only."
                      % (icao, type(error).__name__, error))
            continue
        substitution["object_clusters"] = clusters
        for finding in findings:
            if finding.get("kind") != CLUSTER_FINDING_TOO_FAR:
                continue
            UI.vprint(
                1,
                "   [flat-site] %s: REFUSED a %d-placement cluster (%d "
                "fallback-claimed) %.2f km from its apt.dat extent (bound "
                "%.2f km, %.2f km2) — a flat site does not flatten another "
                "airport."
                % (icao, finding.get("placements") or 0,
                   finding.get("fallback_placements") or 0,
                   finding.get("distance_km") or 0.0,
                   finding.get("max_km") or 0.0,
                   finding.get("extent_area_km2") or 0.0))
        if clusters:
            UI.vprint(
                1,
                "   [flat-site] %s: %d claimed object placement(s) outside "
                "the apt.dat extent form %d cluster(s) within the %.2f km "
                "bound — one synthetic inset each (%s), NEVER one grown "
                "bbox (the open water between them stays sea); each still "
                "faces the feather-datum check at the bake."
                % (icao, len(placements), len(clusters),
                   _config.FLAT_SITE_CLUSTER_MAX_KM,
                   ", ".join("%d placements (%d fallback) / %.2f km2"
                             % (c["placements"],
                                c.get("fallback_placements") or 0,
                                c["extent_area_km2"])
                             for c in clusters)))


# =====================================================================
# R21 — LAND-CONNECTED CONTINUITY
# (docs/specs/round21-land-connected-continuity-spec.md; owner ruling
#  2026-08-12 "LAND-CONNECTED CONTINUITY, NO DECLARATIONS".)
# =====================================================================
# THE LAW.  A flat site is one FAMILY of footprints — the constant core
# and the claimed-object clusters the datum check admitted.  Where two
# members of that family stand on ONE SEA-BOUNDED LAND COMPONENT, the
# land BETWEEN them is the same reclaimed ground and grades with them:
# the isthmus joins the flat extent automatically, at the airport's own
# Z0, with the component's sea edge taking the wall it already takes.
#
# IT IS AUTOMATIC, NOT DECLARED.  R17-2's ``flat_site_declared_corridors``
# asked the owner to type the causeway's bounding box into a per-tile
# cfg; it retires with this round (owner ruling above).  Nothing here
# reads a declaration, and the same measurement runs for every airport
# and every user.
#
# IT IS MEASURED, NEVER CONJURED.  The connecting ground must BE LAND in
# the tile's own coastline data (VHHH's causeway is: the airport
# platform and the east island are one 21.2 km² sea-bounded component,
# the neck ~148 m wide).  Where the data carries no land bridge there is
# no isthmus and nothing is baked — this law cannot manufacture land,
# and a claim across open water is the thing R8-1 refused.
#
# THREE BOUNDS, each of which alone stops a mainland from flattening:
#   1. ISLAND.  The component must not reach the working frame's edge.
#      A mainland component inside a 1°x1° tile always does, and a tile
#      with no coastline data at all is one frame-touching component —
#      so HECA (no sea) and every inland airport are structurally out.
#   2. FAMILY.  At least TWO members of one airport's family must stand
#      on that component.  One footprint has nothing to be continuous
#      WITH, which is every ordinary coastal airport.
#   3. BETWEEN.  Only the land pieces that TOUCH TWO OR MORE members,
#      clipped to the members' convex hull.  Land hanging off a single
#      member is not connecting anything, and the hull is what "between"
#      means — the whole component never flattens.

#: The provenance kinds of the family's members, and of the connecting
#: land this law bakes.  Spelled here because this module decides them;
#: ``O4_Vector_Map`` twin-asserts its own copies against these.
CORE_INSET_KIND = "synthetic_flat_site"
CLUSTER_INSET_KIND = "synthetic_flat_site_object_cluster"
ISTHMUS_INSET_KIND = "flat_site_isthmus"

#: How far a land component may come to the tile frame and still count
#: as sea-bounded (degrees; ~1 cm).  Not a tuning knob: the coastline
#: cutter lands frame-touching components exactly ON the frame, so this
#: only absorbs float noise.
ISLAND_FRAME_TOLERANCE_DEG = 1e-7


def _member_boxes(stamped, icao):
    """One airport's admitted family footprints, tile-relative boxes.

    Reads the PROVENANCE the bake has just written — never the
    substitution request — so a cluster the R11-2 datum gate refused is
    not a member: the family is what actually landed on the DEM.
    """
    from shapely import geometry

    boxes = []
    for entry in stamped or ():
        if str(entry.get("icao") or "") != str(icao or ""):
            continue
        if entry.get("kind") not in (CORE_INSET_KIND, CLUSTER_INSET_KIND):
            continue
        extent = entry.get("extent_tile_degrees")
        if not extent or len(extent) != 4:
            continue
        try:
            x0, y0, x1, y1 = (float(v) for v in extent)
        except (TypeError, ValueError):
            continue
        box = geometry.box(min(x0, x1), min(y0, y1),
                           max(x0, x1), max(y0, y1))
        if box.is_valid and box.area:
            boxes.append((entry.get("kind"), box))
    return boxes


def _island_component(land, core_box):
    """The land component the airport stands on, or ``None``.

    The component containing the core extent's CENTRE, and failing that
    the one holding most of the core extent — a flat-site extent is a
    rectangle, and at VHHH it also covers part of Lantau's north shore,
    so "the component the rectangle touches" is not an answer.

    ISLAND TEST: the component must not reach the working frame.  A
    mainland reaches it; an island does not.
    """

    if land is None or getattr(land, "is_empty", True):
        return None, "no land data"
    pieces = [piece for piece in getattr(land, "geoms", [land])
              if piece is not None and not piece.is_empty]
    centre = core_box.centroid
    found = None
    for piece in pieces:
        try:
            if piece.contains(centre) or piece.buffer(1e-9).contains(centre):
                found = piece
                break
        except Exception:                                  # pragma: no cover
            continue
    if found is None:
        best_area = 0.0
        for piece in pieces:
            try:
                overlap = piece.intersection(core_box).area
            except Exception:                              # pragma: no cover
                continue
            if overlap > best_area:
                best_area, found = overlap, piece
    if found is None:
        return None, "the core extent holds no land"
    minx, miny, maxx, maxy = found.bounds
    tol = ISLAND_FRAME_TOLERANCE_DEG
    if (minx <= tol or miny <= tol or maxx >= 1.0 - tol
            or maxy >= 1.0 - tol):
        return None, "mainland (the land component reaches the tile frame)"
    return found, None


def airport_island(tile, core):
    """``(island, refusal)`` — the sea-bounded land component the airport
    stands on (:func:`_island_component` over the tile's cached land), the
    R21 test the #1885 shore-road hold reads: ``core`` is the airport's
    own extent (tile-relative).  ``(None, why)`` with no coastline data,
    on a mainland component, or when the extent holds no land."""
    import O4_Vector_Map as VMAP

    land = VMAP.cached_tile_land_area(tile)
    if land is None:
        return None, "no coastline data on disk"
    return _island_component(land, core)


def _connecting_pieces(island, members):
    """The land BETWEEN the family's footprints, on ``island``.

    ``members`` — the family's boxes.  Returns ``(polygon, cut, why)``:
    the connecting land, whether the "between" clip removed part of a
    connecting piece, and a DIAGNOSTIC dict.

    ``why`` exists because "no isthmus" has three different causes — no
    residual land at all (the footprints already cover it), residual land
    that joins nothing (every piece touches one member), and residual
    land the between-clip removed — and one message for three causes is
    an attribution nobody can make afterwards.
    """
    from shapely import geometry, ops

    residual = island
    for box in members:
        try:
            residual = residual.difference(box)
        except Exception:                                  # pragma: no cover
            return geometry.Polygon(), False, {"error": "difference failed"}
    pieces = [piece for piece in getattr(residual, "geoms", [residual])
              if piece is not None and not piece.is_empty]
    why = {"pieces": len(pieces), "best_touch": 0, "joined_area": 0.0,
           "clipped_area": 0.0}
    joining = []
    for piece in pieces:
        touched = 0
        for box in members:
            try:
                if piece.buffer(1e-12).intersects(box):
                    touched += 1
            except Exception:                              # pragma: no cover
                continue
        why["best_touch"] = max(why["best_touch"], touched)
        if touched >= 2:
            joining.append(piece)
    if not joining:
        return geometry.Polygon(), False, why
    try:
        joined = ops.unary_union(joining)
        between = ops.unary_union(members).convex_hull
        clipped = joined.intersection(between)
    except Exception:                                      # pragma: no cover
        return geometry.Polygon(), False, why
    why["joined_area"] = float(joined.area)
    why["clipped_area"] = float(
        0.0 if clipped is None or clipped.is_empty else clipped.area)
    if clipped is None or clipped.is_empty:
        return geometry.Polygon(), bool(joined.area), why
    cut = clipped.area < joined.area * (1.0 - 1e-9)
    return clipped, cut, why


def island_continuity_regions(tile, stamped) -> list:
    """R21 — the CONNECTING LAND to grade, one entry per airport family.

    ``stamped`` is the flat-site provenance the bake has just written.
    Returns ``[{icao, z0_m, polygon, area_km2, island_area_km2,
    members, clipped}]`` — ``polygon`` in the vector map's TILE-RELATIVE
    frame, ready for a masked constant inset at ``z0_m``.

    Empty (with a reason at verbosity 1) whenever any bound fails: no
    coastline data on disk, a mainland component, a single-member
    family, or no land actually joining two members.  Never raises: a
    failure here leaves the real surface in place.
    """
    import O4_Geo_Utils as GEO

    if not stamped:
        return []
    try:
        import O4_Vector_Map as VMAP

        land = VMAP.cached_tile_land_area(tile)
    except Exception as error:                             # pragma: no cover
        UI.vprint(1, "   [flat-site] land-connected continuity: no land "
                     "reading (%s) — nothing joined."
                     % type(error).__name__)
        return []
    if land is None:
        UI.vprint(
            0,
            "   [flat-site] land-connected continuity: NO COASTLINE DATA "
            "on disk for this tile — the isthmus law is inert (it never "
            "downloads; run the tile's step 1 first).")
        return []
    metres_lat = GEO.lat_to_m
    metres_lon = GEO.lon_to_m(float(getattr(tile, "lat", 0)) + 0.5)
    out = []
    seen = []
    for entry in stamped:
        icao = str(entry.get("icao") or "")
        if not icao or icao in seen:
            continue
        seen.append(icao)
        family = _member_boxes(stamped, icao)
        cores = [box for kind, box in family if kind == CORE_INSET_KIND]
        if not cores or len(family) < 2:
            continue
        island, refusal = _island_component(land, cores[0])
        if island is None:
            UI.vprint(1, "   [flat-site] %s: no isthmus — %s."
                         % (icao, refusal))
            continue
        on_island = []
        for _kind, box in family:
            try:
                if box.intersects(island):
                    on_island.append(box)
            except Exception:                              # pragma: no cover
                continue
        if len(on_island) < 2:
            UI.vprint(
                1,
                "   [flat-site] %s: no isthmus — only %d family footprint(s) "
                "stand on the island component."
                % (icao, len(on_island)))
            continue
        polygon, clipped, why = _connecting_pieces(island, on_island)
        if polygon is None or polygon.is_empty:
            scale = metres_lat * metres_lon / 1e6
            UI.vprint(
                0,
                "   [flat-site] %s: no isthmus — %d footprint(s) on a %.2f "
                "km2 island leave %d residual land piece(s), best touching "
                "%d footprint(s); joined %.4f km2, between-clip left %.4f "
                "km2. %s"
                % (icao, len(on_island),
                   island.area * scale, why.get("pieces", 0),
                   why.get("best_touch", 0),
                   why.get("joined_area", 0.0) * scale,
                   why.get("clipped_area", 0.0) * scale,
                   "The family's footprints already cover the connecting "
                   "land." if not why.get("pieces") else
                   ("No residual piece joins two footprints (they are "
                    "separated by water)." if why.get("best_touch", 0) < 2
                    else "The between-clip removed the joining land.")))
            continue
        z0 = entry.get("z0_m")
        if z0 is None:
            continue
        out.append({
            "icao": icao,
            "z0_m": float(z0),
            "polygon": polygon,
            "area_km2": round(polygon.area * metres_lat * metres_lon / 1e6, 4),
            "island_area_km2": round(
                island.area * metres_lat * metres_lon / 1e6, 4),
            "members": len(on_island),
            "clipped": bool(clipped),
        })
    return out
