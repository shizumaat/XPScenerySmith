"""THE PRODUCTION DEM FRAME (RULINGS 03j; M1 open question 5).

The surface the mesh drapes on is NOT the authored ``.hgt`` + inset
(``dem.py``'s ``DemSampler``): it is Ortho4XP's tile DEM after the
production prelude — composite assembly, working-grid densification over
inset tiles, tile-overlay bake, ``smooth_raster_over_airports`` (the
per-airport blur at ``apt_smoothing_pix``), the cached-inset bake and the
flat-site substitution — queried BILINEARLY on the baked working grid,
which is exactly what ``Triangle4XP.altitude()`` renders and what
``include_patches`` samples for every patch node (``tile.dem.alt_vec``).
v1 reaches the same surface through its ``elevation._load_airport_
dem`` → ``O4_Vector_Map.compose_tile_dem_from_disk``; v2 calls the core
accessor DIRECTLY (the core is not v1: plan §1 "the core's inset
machinery stays core-side").  Nothing here imports ``auto_patch``.

READ-ONLY.  ``compose_tile_dem_from_disk(write_alt_file=False)`` keeps
the raster in memory; the tile's own ``Tiles/`` directory (lane-local)
is the only thing the core creates.  The shared-repo write guard is
armed by the CLI around the whole build (``pipeline/__main__``), so a
write the prelude attempted into the corpus refuses at the call and the
build reports it — never a private inset cut, never a download.

THE FRAME IS REFUSED WHEN COLD (the harness's ``require_dem_frame``
semantics, ``tools/harness/build_airport.py``): no base raster, no cached
airports OSM layer (no smoothing masks), no ``<tile>_airport_insets``
directory, or a bake that reports NO inset for the airport while its
inset file exists (the swallowed-degradation class of 2026-08-07).  Each
is a :class:`ColdDemFrame` naming the artefact and the ``--refresh-data``
scope; ``allow_degraded=True`` (the CLI's ``--allow-degraded-dem``)
accepts the degraded surface KNOWINGLY and records every problem in the
provenance — it authorises no write.

One baked raster per 1° tile the airport touches, composed lazily: a
straddling airport (SPLP, −13/−77 and −13/−78) samples each point from
ITS tile's raster — the two tiles ballot their working grids identically
(``seam_harmonized_ballot_insets``), so the seam agrees, and the seam
pins v2 mints (``constraints/seams.py``) carry the value the neighbour
tile drapes.
"""
from __future__ import annotations

import json
import math
import math as _m
import os
import sys
import typing as _t
from pathlib import Path

import numpy as np
from O4_Airport_Modes import DEFAULT_MODE as _MODE_VALUED_KEYS
from O4_Airport_Modes import mode_admits, normalize_mode, resolved_inset_mode

from ..model.frame import Frame
from .dem import hgt_name, resolve_dem_files

__all__ = ["ColdDemFrame", "ProductionDem", "baked_cell", "load_production_dem",
           "frame_state", "TileWater", "cold_frame_code",
           "COLD_CACHE_CODE", "FETCH_FAILED_CODE", "BASE_MISSING_CODE"]

#: Posts per axis the inland-body level is sampled on (the median of a
#: body's own DEM cells; a 32x32 grid inside the body is plenty for a
#: level and bounds the cost of a pathological polygon).
_LEVEL_GRID = 32

#: Issue #1408: the lat/lon window :meth:`ProductionDem.water_geometry`
#: reads candidates from is the clip box's own inverse projection, grown
#: by this margin.  A polygon whose lat/lon box misses the window cannot
#: reach the clip in the frame: its entered vertices lie within the
#: sagitta of the curved image of its box, and for a box no wider than
#: :data:`_WATER_WINDOW_SPAN_DEG` that sagitta is tens of metres, while
#: 0.05° is kilometres below 80° of latitude.  A SAFETY MARGIN, not a
#: tuned threshold: it only decides what is projected, never the result.
_WATER_WINDOW_PAD_DEG = 0.05
#: A polygon whose lat/lon box is wider than this (a lake the cached
#: layer runs on past the tile edge) is always a candidate: the sagitta
#: bound above is only claimed for boxes this size.
_WATER_WINDOW_SPAN_DEG = 0.5

#: The engine tree this package lives in (``src/auto_patch_v2/airport``).
ENGINE_DIR = Path(__file__).resolve().parents[3]


class ColdDemFrame(RuntimeError):
    """The production frame cannot be composed from cached disk state."""


def frame_state(elevation_root: str, osm_root: str, lat: int, lon: int,
                icao: str, required_box: tuple | None = None,
                expects_inset: bool = True
                ) -> tuple[dict, list[str]]:
    """Filesystem-only cache warmth for one tile (``dem_cache_state``):
    ``(state, problems)`` — pure path inspection, never a fetch.

    ``required_box`` is THIS airport's required inset extent (the
    aerodrome boundary plus ``airport_elevation_inset_margin_m``, from
    ``O4_Airport_Elevation_Insets._airport_bounding_boxes``).  Given it,
    the per-airport check runs too: a present ``_airport_insets``
    directory says nothing about whether THIS airport has an inset in it,
    or whether the one there was cut for a box that still contains what
    the airport needs.  Until 2026-09-17 this function tested only
    ``os.path.isdir`` and took ``icao`` without ever using it for the
    inset, so a MISSING or STALE inset read as a warm frame.

    The predicate is the ENGINE's own
    (``O4_Airport_Elevation_Insets.airport_inset_frame_problem``) —
    imported, never copied — so what the app RE-CUTS and what the harness
    REFUSES cannot drift.  Without ``required_box`` the behaviour is
    exactly as before, and the core is not imported at all.
    """
    hgt, tif, _js = resolve_dem_files(elevation_root, lat + 0.5, lon + 0.5, icao)
    stem = hgt_name(lat, lon)
    block = f"{(lat // 10) * 10:+03d}{(lon // 10) * 10:+04d}"
    short = f"{lat:+03d}{lon:+04d}"
    ins_dir = os.path.join(elevation_root, block, stem + "_airport_insets")
    layer = os.path.join(osm_root, block, short, short + "_airports.osm.bz2")
    (base, fallback) = _base_raster(hgt, lat, lon)
    state = {"tile": [lat, lon], "tile_stem": stem, "base_raster": base,
             "base_raster_present": os.path.isfile(base),
             "airport_insets_dir": ins_dir,
             "airport_insets_present": os.path.isdir(ins_dir),
             "airport_inset": tif, "airports_layer": layer,
             "airports_layer_present": os.path.isfile(layer)}
    if fallback is not None:
        # Issue #1743: the tile build read this cell from a fallback
        # source (#561/#1603), so the frame is warm on THAT raster.
        state["base_raster_fallback"] = fallback
    problems: list[str] = []
    if not state["base_raster_present"]:
        problems.append(f"NO base raster {hgt} — the core would DOWNLOAD it "
                        f"or hand back an all-zero surface (--refresh-data dem)")
    if not state["airports_layer_present"]:
        problems.append(f"NO cached airports OSM layer {layer} — no smoothing "
                        f"masks, the surface stays UNSMOOTHED "
                        f"(--refresh-data osm_layers)")
    if not expects_inset:
        # §A.6 patch∖inset (spec §B row 13): this airport is PATCHED but
        # outside the inset selection, so it solves on the base raster
        # without meter-class data — exactly what every airport with no
        # provider coverage does today.  A missing inset is then not a
        # problem, there is no refusal and nothing is warmed.  An orphan
        # inset that IS on disk is still baked and still recorded (owner
        # Q3, RULINGS 2026-09-18c).
        state["expects_inset"] = False
    elif not state["airport_insets_present"]:
        problems.append(f"NO airport elevation insets dir {ins_dir} — the base "
                        f"surface only, while production bakes insets "
                        f"(--refresh-data dem)")
    elif required_box is not None:
        # THE PER-AIRPORT CHECK.  Only reached with the directory there:
        # a whole-tile miss is already named above, and naming it twice
        # would say the same cold cache in two voices.
        import O4_Airport_Elevation_Insets as INSETS
        state["airport_inset_required_box"] = [float(v) for v in required_box]
        problem = INSETS.airport_inset_frame_problem(lat, lon, icao,
                                                     required_box)
        if problem is not None:
            (state["airport_inset_problem_kind"], text) = problem
            if state["airport_inset_problem_kind"] == "empty":
                # DECLARED EMPTY, not cold (2026-09-18, LSGP/LSGY).  The
                # bake DECLINES a raster under the valid-pixel rule out
                # loud and grades on the base DEM; a declared state is
                # never a silent degrade, so it is recorded and reported
                # and it warms, refuses and degrades NOTHING.  The relic
                # is re-fetched where fetches belong: the tile build's
                # own inset pass, or an explicit --refresh-data dem.
                state["airport_inset_declared_empty"] = text
            elif state["airport_inset_problem_kind"] == "packs":
                # THE PACK SET MOVED (owner ruling 2026-09-17c (1)).  A
                # KNOWN, SELF-HEALING state, never a refusal: the tile's
                # own inset pass re-fetches and re-masks it, out loud
                # ("was masked with a different set of installed scenery
                # packs - refetching").  Refusing the airport for it
                # would take the tile down for a cache the app is about
                # to repair — the 2026-09-18k (3) class exactly.  The
                # HARNESS refuses it instead, because there a re-fetch
                # is a shared-repo write as a build side effect.
                state["airport_inset_pack_set_moved"] = text
            else:
                # A "missing" inset WITH an index record is a fetch that
                # was made and failed (the core's own reading, issue
                # #121); without one, nothing ever asked.  The refusal's
                # code says which (issue #1352).
                state["airport_inset_fetch_failed"] = bool(
                    state["airport_inset_problem_kind"] == "missing"
                    and INSETS.airport_has_inset_index_record(lat, lon, icao))
                problems.append(text)
    return state, problems


def _base_raster(hgt: str, lat: int, lon: int) -> tuple[str, str | None]:
    """The base file the tile build reads for cell ``(lat, lon)``, and the
    fallback CODE when it is a substituted cell (``None`` otherwise).

    THE SAME CHAIN the core's reader walks
    (``elevation_access.base_fallback.cell_file``, issue #1743): the
    configured ``.hgt`` when it is on disk, else the first ranked fallback
    whose own cache file is valid, in the same block directory.  A cell
    the tile build meshed on its Copernicus stand-in is therefore warm,
    and the patch solves on the ground the mesh drapes on.  Pure path
    inspection: never a fetch.
    """
    if os.path.isfile(hgt):
        return (hgt, None)
    try:
        import O4_Airport_Elevation_Insets as PROVIDERS
        from elevation_access import base_fallback
        from elevation_access.base_tiles import cached_elevation_file_is_valid
        if not PROVIDERS.elevation_providers_dict:
            PROVIDERS.initialize_elevation_providers_dict()
        paths = base_fallback.fallback_cache_paths(
            PROVIDERS.elevation_providers_dict, lat, lon)
    except Exception:              # no core on the path: the .hgt alone
        return (hgt, None)
    folder = os.path.dirname(hgt)
    for (code, path) in paths.items():
        candidate = os.path.join(folder, os.path.basename(path))
        if cached_elevation_file_is_valid(candidate):
            return (candidate, code)
    return (hgt, None)


#: The refusal codes of a cold frame (``O4_Tile_Failures.CATALOGUE``):
#: the cache was never filled for this airport, or a download was tried
#: and failed.  A provider with no coverage is not cold at all
#: (``airport_inset_frame_problem`` yields ``None``), and neither is an
#: airport outside the inset selection (§A.6).
COLD_CACHE_CODE = "airport_elevation_missing"
FETCH_FAILED_CODE = "airport_elevation_offline"
#: Issue #1743: the BASE cell under the airport, not its detailed inset,
#: is what was missing — the message must not blame the inset.
BASE_MISSING_CODE = "airport_base_elevation_missing"


def cold_frame_code(state: dict, tried: str | None = None) -> str:
    """The catalogue code naming WHY a frame is cold: a download that was
    tried and failed (a recorded warm attempt, or an inset index record
    with an unanswered provider), a base cell that is not on disk, or an
    inset cache this build never filled."""
    if tried or state.get("airport_inset_fetch_failed"):
        return FETCH_FAILED_CODE
    if state and not state.get("base_raster_present", True):
        return BASE_MISSING_CODE
    return COLD_CACHE_CODE


def _inset_mode_of(tile) -> str:
    """The tile's normalised inset mode, for the provenance record."""
    try:
        return resolved_inset_mode(tile)
    except Exception:                                    # pragma: no cover
        return "?"


def baked_cell(lat, lon, tile_lat: int, tile_lon: int,
               frame: tuple[float, float, float, float], nx: int, ny: int):
    """``(iy, ix, iyp, ixp, ry, rx)``: the working-grid cell the mesh's
    bilinear query (``DEM.alt_vec_baked``) reads at each point of a baked
    ``ny x nx`` raster whose ``frame`` is ``(x0, x1, y0, y1)`` in degrees
    from the tile corner — the corner rows/columns and the fractions.
    Shared by :class:`_BakedTile` and the cursor's point reader
    (``o4_engine.base_elevation``), which reads only those four posts."""
    x0, x1, y0, y1 = frame
    Nx, Ny = nx - 1, ny - 1
    x = np.clip(np.asarray(lon, dtype=np.float64) - tile_lon, x0, x1)
    y = np.clip(np.asarray(lat, dtype=np.float64) - tile_lat, y0, y1)
    px = (x - x0) / (x1 - x0) * Nx
    py = (y1 - y) / (y1 - y0) * Ny
    ix = np.minimum(px.astype(np.int64), Nx)
    iy = np.minimum(py.astype(np.int64), Ny)
    return iy, ix, np.minimum(iy + 1, Ny), np.minimum(ix + 1, Nx), py - iy, px - ix


class _BakedTile:
    """One tile's baked working raster and the mesh's bilinear query
    (``O4_DEM_Utils.DEM.alt_vec_baked``, reproduced vectorised so the
    array is read once and the core object is released)."""

    def __init__(self, lat: int, lon: int, alt_dem: np.ndarray,
                 x0: float, x1: float, y0: float, y1: float,
                 inset_provenance: list | None = None,
                 flat_site_provenance: list | None = None,
                 overlay_provenance: dict | None = None,
                 flat_site_decisions: dict | None = None) -> None:
        self.lat, self.lon = lat, lon
        # a float32 raster stays float32 (a fine grid is 4 GB, its copy 8):
        # every read widens the post exactly, so the sample's bits are the same
        self.alt = (alt_dem if getattr(alt_dem, "dtype", None) == np.float32
                    else np.asarray(alt_dem, dtype=np.float64))
        self.x0, self.x1, self.y0, self.y1 = x0, x1, y0, y1
        # THE CORE'S OWN RECORDS on the composed raster, kept for the
        # flat-site detector (RULINGS 2026-09-05k-2): the insets that
        # baked (their ``native_resolution_m`` is the source class), the
        # tile-wide overlay, the core's ``synthetic_flat_site`` stamps, and
        # DEM prep's ONE flat-site decision per airport (issue #932,
        # ``airport/flat_site_prep.py``; the build reads it, never
        # re-measures).
        self.inset_provenance = list(inset_provenance or [])
        self.flat_site_provenance = list(flat_site_provenance or [])
        self.overlay_provenance = dict(overlay_provenance or {})
        self.flat_site_decisions = dict(flat_site_decisions or {})

    def sample(self, lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
        ny, nx = self.alt.shape
        iy, ix, iyp, ixp, ry, rx = baked_cell(
            lat, lon, self.lat, self.lon, (self.x0, self.x1, self.y0, self.y1), nx, ny)
        a = self.alt
        return (a[iy, ix] * (1 - rx) * (1 - ry) + a[iy, ixp] * rx * (1 - ry)
                + a[iyp, ix] * (1 - rx) * ry + a[iyp, ixp] * rx * ry)

    def sample_one(self, lat: float, lon: float) -> float:
        """:meth:`sample` at ONE finite point, in plain floats: the same
        IEEE operations in the same order (``baked_cell``'s clip, scale,
        truncation and fractions; the bilinear sum left to right), so the
        value is bit-equal -- without the array set-up a point read paid
        (#2206: 590k point reads at KATL's planar stage)."""
        ny, nx = self.alt.shape
        x0, x1, y0, y1 = self.x0, self.x1, self.y0, self.y1
        Nx, Ny = nx - 1, ny - 1
        x = min(max(float(lon) - self.lon, x0), x1)
        y = min(max(float(lat) - self.lat, y0), y1)
        px = (x - x0) / (x1 - x0) * Nx
        py = (y1 - y) / (y1 - y0) * Ny
        ix, iy = min(int(px), Nx), min(int(py), Ny)
        ixp, iyp = min(ix + 1, Nx), min(iy + 1, Ny)
        rx, ry = px - ix, py - iy
        a = self.alt
        return float(float(a[iy, ix]) * (1 - rx) * (1 - ry) + float(a[iy, ixp]) * rx * (1 - ry)
                     + float(a[iyp, ix]) * (1 - rx) * ry + float(a[iyp, ixp]) * rx * ry)


class TileWater:
    """ONE TILE'S WATER WITNESS (owner RULINGS 2026-09-09m; mechanism 09o
    (1)) — the polygons and the LEVEL each one holds.

    The polygons are the core's own, read through
    ``O4_Vector_Map.cached_tile_water``: the coastline partition's SEA
    (``sea_area_from_coastline``, the tree's single SEA/LAND
    implementation) and the tile's cached ``water`` layer — the same
    layers the mesh's masks are built from.  Nothing here re-derives
    them, and nothing here downloads: a tile with no cached layer
    answers "not water" everywhere and says so in :meth:`state`.

    THE LEVEL RULE (spec §1.2):

    * SEA → ``0.0`` — the datum ``sea_smoothing_mode=zero`` levels the
      mesh's own sea triangles to;
    * an INLAND BODY → the MEDIAN of the production DEM over that body,
      one level per polygon, computed on first touch.  The engine's
      inland treatment (``tile.water_smoothing``) iterates a per-triangle
      mean, i.e. it converges a body to ONE level; the body's own DEM
      median is that level, robust to the bank cells the polygon edge
      clips.

    Queries are vectorised through a shapely ``STRtree`` — never a
    per-point containment loop.
    """

    def __init__(self, lat: int, lon: int, sea, inland) -> None:
        from shapely import STRtree
        from shapely.geometry import MultiPolygon, Polygon
        self.lat, self.lon = int(lat), int(lon)
        self.has_data = sea is not None or inland is not None
        polys: list = []
        kinds: list[str] = []

        def _add(geom, kind: str) -> None:
            if geom is None or geom.is_empty:
                return
            parts = geom.geoms if isinstance(geom, MultiPolygon) else [geom]
            for p in parts:
                if isinstance(p, Polygon) and not p.is_empty:
                    polys.append(p)
                    kinds.append(kind)

        _add(sea, "sea")
        _add(inland, "inland")
        self.polys = polys
        self.kinds = kinds
        self.n_sea = kinds.count("sea")
        self.n_inland = kinds.count("inland")
        self._level: list[float | None] = [
            0.0 if k == "sea" else None for k in kinds]
        self._tree = STRtree(polys) if polys else None
        self._bounds: np.ndarray | None = None

    def bounds_ll(self) -> np.ndarray:
        """``(N, 4)`` ``(minx, miny, maxx, maxy)`` of each polygon in
        tile-relative degrees — frame-free, so computed ONCE per tile and
        shared by every airport's :meth:`ProductionDem.water_geometry`
        (issue #1408)."""
        if self._bounds is None:
            import shapely
            self._bounds = (shapely.bounds(np.asarray(self.polys, dtype=object))
                            if self.polys else np.zeros((0, 4)))
        return self._bounds

    # ── the query ───────────────────────────────────────────────────
    def index_of(self, lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
        """The covering polygon's index per point, ``-1`` where none."""
        out = np.full(np.shape(lat), -1, dtype=np.int64)
        if self._tree is None or out.size == 0:
            return out
        from shapely import points as _points
        pts = _points(np.asarray(lon, float) - self.lon,
                      np.asarray(lat, float) - self.lat)
        # NOTE the predicate direction: shapely evaluates it as
        # ``input.predicate(tree_geometry)``, so "covers" would ask
        # whether the POINT covers the polygon.  For a point against a
        # polygon "intersects" is exactly "covered by it", boundary
        # included.
        hit_pt, hit_poly = self._tree.query(pts, predicate="intersects")
        # the FIRST hit wins; sea polygons come first, so a body inside
        # the sea's own multipolygon reads as sea (its level is 0.0 too)
        for i, j in zip(hit_pt[::-1], hit_poly[::-1]):
            out.reshape(-1)[int(i)] = int(j)
        return out

    def level_of(self, index: int, sampler) -> float:
        """The water level of polygon ``index`` (module docstring)."""
        lvl = self._level[index]
        if lvl is not None:
            return lvl
        gx, gy = self._level_posts(self.polys[index])
        z = (np.asarray(sampler(gy + self.lat, gx + self.lon), float)
             if gx.size else np.empty(0))
        z = z[np.isfinite(z)]
        # NO SAMPLE IS NO LEVEL (issue #623): NaN, which every reader of
        # ``water_many`` already treats as "no datum here" — never 0.0, a
        # sea level an inland body does not hold.
        lvl = float(np.median(z)) if z.size else float("nan")
        self._level[index] = lvl
        return lvl

    @staticmethod
    def _level_posts(poly) -> tuple[np.ndarray, np.ndarray]:
        """The posts a body's level is the DEM median of — INSIDE THE
        BODY AND INSIDE THIS TILE (issue #623).  The cached water layer
        is not cut at the tile edge: a lake that runs on into the next
        tiles keeps its whole outline, and the tile's raster answers a
        post beyond its edge with the EDGE cell (``_BakedTile.sample``
        clips).  A grid over the whole outline then reads the level of a
        lake off the mountainside at the tile edge — measured: a 532 m
        lake levelled at 1,798 m, 15 strip vertices pinned to it."""
        from shapely import contains_xy
        from shapely.geometry import box
        own = poly.intersection(box(0.0, 0.0, 1.0, 1.0))
        if own.is_empty:
            return np.empty(0), np.empty(0)
        minx, miny, maxx, maxy = own.bounds
        gx, gy = np.meshgrid(np.linspace(minx, maxx, _LEVEL_GRID),
                             np.linspace(miny, maxy, _LEVEL_GRID))
        gx, gy = gx.ravel(), gy.ravel()
        keep = contains_xy(own, gx, gy)
        if keep.any():
            return gx[keep], gy[keep]
        c = own.representative_point()           # a sliver: a point of it
        return np.array([c.x]), np.array([c.y])

    def state(self) -> dict:
        return {"tile": [self.lat, self.lon], "has_data": self.has_data,
                "sea_polygons": self.n_sea, "inland_polygons": self.n_inland}


def _entered(coords, enter, lon0: float, lat0: float):
    """``(N, 2)`` tile-local ``(lon, lat)`` offsets -> frame metres through
    the §46 ENTRY projection.

    The water mask stores its rings as offsets from the tile's own
    south-west corner, so the absolute lat/lon is rebuilt here and handed
    to ``Frame.entry`` ONE POINT AT A TIME — that callable is the only
    place in the tree that snaps an entering coordinate to
    ``emit.identity.input_quantum_m``, and a numpy re-spelling of its
    arithmetic beside it is exactly the duplicate §46 removed elsewhere.
    An empty ring keeps its shape so ``shapely.transform`` is happy.
    """
    if len(coords) == 0:                        # pragma: no cover - guard
        return np.zeros((0, 2), dtype=np.float64)
    return np.array([enter(float(lo) + lon0, float(la) + lat0)
                     for lo, la in coords], dtype=np.float64)


class ProductionDem:
    """``DemSample`` over the production tile rasters (one per tile,
    composed on first touch)."""

    def __init__(self, frame: Frame, icao: str, elevation_root: str,
                 osm_root: str, xplane_root: str, *, allow_degraded: bool = False,
                 out: _t.Callable[[str], None] = print,
                 seed_tiles: _t.Mapping[tuple[int, int], _t.Any] | None = None,
                 core_hosted: bool = False,
                 declared_tiles: _t.Iterable[tuple[int, int]] | None = None,
                 ) -> None:
        self.frame = frame
        self.icao = icao
        self.elevation_root = elevation_root
        self.osm_root = osm_root
        self.xplane_root = xplane_root
        self.allow_degraded = bool(allow_degraded)
        #: This airport's REQUIRED inset box per tile, kept so the frame
        #: record can state it beside what was requested and delivered.
        self._required_boxes: dict[tuple[int, int], tuple | None] = {}
        self.core_hosted = bool(core_hosted)
        #: The tiles this build OWNS or was told to warm: the airport's own
        #: cell, plus every cell a class-S boundary choice declared (§C.3
        #: ``boundary_policy == "neighbour"``).  A cold tile OUTSIDE this
        #: set is read CONTEXT-ONLY and never refuses (§C.1 class M).
        self.declared_tiles: set = {
            (int(_m.floor(frame.origin[0])), int(_m.floor(frame.origin[1])))}
        for _cell in (declared_tiles or ()):
            self.declared_tiles.add((int(_cell[0]), int(_cell[1])))
        self._out = out
        self.provenance: dict[str, str] = {"frame": "production",
                                           "query": "bilinear on the baked working grid"}
        self._tiles: dict[tuple[int, int], _BakedTile | None] = {}
        self._water: dict[tuple[int, int], TileWater | None] = {}
        #: §39 (i) (owner RULINGS 2026-09-13cg): the SHORE LINEWORK the
        #: mesh constrains, per tile — a different question from
        #: _water ("is this point wet") and a different product.
        self._shore: dict[tuple[int, int], list] = {}
        from pyproj import Transformer  # local: geodesy stays in the loaders
        self._inv = Transformer.from_crs(frame.crs, "EPSG:4326", always_xy=True)
        #: The EXACT forward projection, for the INTEGER TILE CORNERS
        #: :meth:`bounds` projects — a derived constant, not a coordinate
        #: entering the layout (§46 (9) census row 15).
        self._fwd = Transformer.from_crs("EPSG:4326", frame.crs, always_xy=True)
        #: §46 (9) CENSUS ROW 16, SWITCHED: the tile's WATER-MASK polygons
        #: are foreign lat/lon — water linework we did not compute — so
        #: they ENTER the frame and take the ENTRY projection
        #: (:meth:`water_geometry`).  Built ONCE here: ``Frame.entry()``
        #: constructs its ``pyproj`` transformers on every call.
        self._enter = frame.entry()
        self._check_corpus()
        # THE HOST'S OWN RASTER, REUSED (a tile build's ``tile.dem``): the
        # frame of record for every patch node the mesh will sample, so
        # it is adopted as-is — never re-composed — and its bake
        # provenance is recorded the same way a lazy composition's is.
        for (lat, lon), dem in sorted((seed_tiles or {}).items()):
            self._tiles[(int(lat), int(lon))] = self._adopt(int(lat), int(lon), dem)

    # ── pickling (the synthetic-first capture) ──────────────────────
    def __getstate__(self) -> dict:
        """``Frame.entry()`` returns a CLOSURE (§46 (4) (a)), which pickle
        cannot serialise — so the capture of `tools/v2_solve_replay.py`
        died on every airport.  The closure is a pure function of
        ``self.frame``, so it is dropped here and rebuilt in
        :meth:`__setstate__` from the frame that IS pickled — the derived
        constant is never carried, never re-derived differently.
        """
        st = dict(self.__dict__)
        st.pop("_enter", None)
        # the #1408 memo is derived from the frame and the witness too
        st.pop("_entered_water", None)
        st.pop("_fine_box_memo", None)
        st.pop("_handed", None)                 # mapped pages, this process's
        return st

    def __setstate__(self, st: dict) -> None:
        self.__dict__.update(st)
        self._enter = self.frame.entry()

    @classmethod
    def over_prep(cls, frame: Frame, icao: str, dem: _t.Any, lat: int, lon: int,
                  water: "TileWater | None",
                  out: _t.Callable[[str], None] = print) -> "ProductionDem":
        """DEM PREP's view of the raster it is preparing (issue #932): the
        SAME sampler the build reads — bilinear on the working grid, the
        source class from the bake's inset records, the water witness —
        over the ONE host tile, before the flat-site substitution lands.
        It never composes, warms or checks another tile (a point off the
        host tile reads NaN), reads no corpus path and writes nothing."""
        self = cls.__new__(cls)
        self.frame, self.icao = frame, icao
        self.elevation_root = self.osm_root = self.xplane_root = ""
        self.allow_degraded, self.core_hosted = True, True
        self._required_boxes = {}
        self.declared_tiles = {(int(lat), int(lon))}
        self._out = out
        self.provenance = {"frame": "dem-prep", "query": "bilinear on the baked working grid"}
        overlay = getattr(dem, "tile_overlay_provenance", None)
        self._tiles = {(int(lat), int(lon)): _BakedTile(
            int(lat), int(lon), dem.alt_dem, dem.x0, dem.x1, dem.y0, dem.y1,
            inset_provenance=list(getattr(dem, "airport_inset_provenance", None) or []),
            overlay_provenance=overlay if isinstance(overlay, dict) else None)}
        self._water = {(int(lat), int(lon)): water}
        self._shore = {}
        from pyproj import Transformer  # local: geodesy stays in the loaders
        self._inv = Transformer.from_crs(frame.crs, "EPSG:4326", always_xy=True)
        self._fwd = Transformer.from_crs("EPSG:4326", frame.crs, always_xy=True)
        self._enter = frame.entry()
        self._seeded_only = True
        return self

    @property
    def degraded_reason(self) -> str:
        """``provenance['degraded']`` alone (``""``: not degraded) — what the
        trend fits ask (``runway_profile.dem_degraded``).  Read whole, the
        provenance names HOW each tile was obtained (host-seeded or
        composed), which differs between the tile builds of one airport and
        refused the shape stage's record on the second (#1645)."""
        return str(self.provenance.get("degraded") or "")

    # ── DemSample protocol ──────────────────────────────────────────
    def z(self, x: float, y: float) -> float:
        """:meth:`z_many` at one point (its transform, its tile, and the
        tile's :meth:`_BakedTile.sample_one`, bit-equal to the array read)."""
        xs, ys = np.array([x]), np.array([y])
        lon, lat = self._inv.transform(np.asarray(xs, dtype=np.float64),
                                       np.asarray(ys, dtype=np.float64))
        lo, la = float(np.asarray(lon)[0]), float(np.asarray(lat)[0])
        if not (math.isfinite(lo) and math.isfinite(la)):
            return float(self.z_many(xs, ys)[0])
        tile = self.tile(math.floor(la), math.floor(lo))
        if tile is None:
            return math.nan
        one = getattr(tile, "sample_one", None)
        return one(la, lo) if one is not None else float(self.z_many(xs, ys)[0])

    def bounds(self) -> tuple[float, float, float, float]:
        lat, lon = self.frame.origin
        t0, t1 = math.floor(lat), math.floor(lon)
        xs, ys = self._fwd.transform([t1, t1 + 1, t1, t1 + 1],
                                     [t0, t0, t0 + 1, t0 + 1])
        return (min(xs), min(ys), max(xs), max(ys))

    # ── the flat-site detector's reads (RULINGS 2026-09-05k-2) ──────
    def posting_m(self) -> float | None:
        """The origin tile's working-grid posting in frame metres (the
        smaller of the two axes) — the step the detector samples the
        raster at, so it reads the DEM's own cells and invents nothing
        between them (v1 ``dem_relief``)."""
        lat, lon = self.frame.origin
        t = self.tile(int(math.floor(lat)), int(math.floor(lon)))
        if t is None:
            return None
        ny, nx = t.alt.shape
        if nx < 2 or ny < 2:
            return None
        xmin, ymin, xmax, ymax = self.bounds()
        return float(min((xmax - xmin) * (t.x1 - t.x0) / (nx - 1),
                         (ymax - ymin) * (t.y1 - t.y0) / (ny - 1)))

    def source_pixel_m(self) -> tuple[float | None, str]:
        """``(pixel_m, whence)`` of the finest source that baked over THIS
        airport, in v1's order (``flat_site.source_class_for_dem``): the
        airport's own inset's ``native_resolution_m`` (``inset``), else
        the tile overlay's ``target_resolution_m`` (``overlay``), else
        ``(None, "base_tier")`` — the base tier's 1- and 3-arcsec postings
        are both coarse; the raster's own posting is NOT consulted (a
        3-arcsec .hgt is upsampled with no record of it).

        §45 (18) (owner RULINGS 2026-09-15bo): the manifest entry is read
        for ``native_resolution_m``, else ``resolution_m``, else the
        INSET'S OWN sidecar (``<inset>.json``, the file the entry's
        ``path`` names) — every N32W098 sidecar of 2026-08-15 was minted
        by a writer that stamped ``native_resolution_m: null``, so KDFW's
        composed 1 m 3DEP frame read ``(None, 'base_tier')`` → ``coarse``
        → ``_lidar_credible`` False.  One line is logged when a fallback
        fires, naming the key and the file."""
        t = self._origin_tile()
        if t is None:
            return None, "unknown"
        finest, note, _entry = self._finest_inset(t)
        if finest is not None:
            if note is not None:
                seen = self.__dict__.setdefault("_pixel_notes", set())
                if note not in seen:
                    seen.add(note)
                    self._out(f"   [inset] {self.icao}: manifest entry carries "
                              f"no native_resolution_m — source pixel "
                              f"{finest:g} m from {note}")
            return finest, "inset"
        try:
            f = float(t.overlay_provenance.get("target_resolution_m"))
        except (TypeError, ValueError):
            f = 0.0
        if f > 0.0:
            return f, "overlay"
        return None, "base_tier"

    def declared_source_class(self) -> str | None:
        """The DEM class the finest inset's provider DECLARES (``.elv``
        ``dem_class=``, #1929; stamped on the manifest entry by the bake),
        or ``None`` -- the pixel rule then classes it.  The same entry
        :meth:`source_pixel_m` reads, so pixel and class never disagree
        about which source they describe."""
        t = self._origin_tile()
        if t is None:
            return None
        _pixel, _note, entry = self._finest_inset(t)
        klass = (entry or {}).get("dem_class")
        return str(klass) if klass else None

    def _origin_tile(self):
        lat, lon = self.frame.origin
        return self.tile(int(math.floor(lat)), int(math.floor(lon)))

    def _finest_inset(self, t) -> tuple[float | None, str | None,
                                         dict | None]:
        """``(pixel_m, note, entry)`` of THIS airport's finest baked inset
        on tile ``t`` (``None``s when none states a pixel)."""
        finest: float | None = None
        note: str | None = None
        chosen: dict | None = None
        for e in t.inset_provenance:
            if not isinstance(e, dict):
                continue
            # v1 ``provenance._entries_for_icao``: an entry naming another
            # airport is not this airport's; one naming none counts
            if e.get("icao") and str(e["icao"]).upper() != self.icao.upper():
                continue
            f, whence = self._entry_pixel_m(e)
            if f is None:
                continue
            if finest is None or f < finest:
                finest, note, chosen = f, whence, e
        return finest, note, chosen

    @staticmethod
    def _entry_pixel_m(entry: dict) -> tuple[float | None, str | None]:
        """One manifest entry's source pixel, §45 (18)'s precedence:
        ``native_resolution_m``, else the entry's ``resolution_m``, else
        the inset's OWN sidecar (``<path>.json``, keys ``resolution_m`` /
        ``native_resolution_m``).  The second member is ``None`` when the
        primary key answered, and otherwise names the key and the file the
        value came from (the caller logs it once)."""
        def _pos(v) -> float | None:
            try:
                f = float(v)
            except (TypeError, ValueError):
                return None
            return f if f > 0.0 else None

        f = _pos(entry.get("native_resolution_m"))
        if f is not None:
            return f, None
        f = _pos(entry.get("resolution_m"))
        if f is not None:
            return f, "the manifest entry's resolution_m"
        path = entry.get("path")
        if not path or not str(path).endswith(".tif"):
            return None, None
        sidecar = str(path)[:-4] + ".json"
        try:
            with open(sidecar, "r", encoding="utf-8") as handle:
                meta = json.load(handle)
        except (OSError, ValueError):
            return None, None
        if not isinstance(meta, dict):
            return None, None
        for key in ("resolution_m", "native_resolution_m"):
            f = _pos(meta.get(key))
            if f is not None:
                return f, f"{key} in {sidecar}"
        return None, None

    def flat_site_decision(self) -> dict | None:
        """DEM prep's flat-site decision record for this airport (issue
        #932: ``airport/flat_site_prep.py`` decided it on the raw raster,
        ``O4_Airport_Elevation_Insets.overlay_flat_site_insets`` kept it on
        the DEM object), or ``None`` when DEM prep decided nothing here
        (flat-site mode off, an airport outside the tile's dictionary)."""
        lat, lon = self.frame.origin
        t = self.tile(int(math.floor(lat)), int(math.floor(lon)))
        if t is None:
            return None
        rec = t.flat_site_decisions.get(self.icao.upper())
        return dict(rec) if isinstance(rec, dict) else None

    def warm_tiles(self) -> frozenset[tuple[int, int]]:
        """The 1° tiles already composed (or seeded) — the rasters a
        caller may sample WITHOUT touching a cold neighbour (the road
        adapter clips the core's tile-wide OSM ways to these)."""
        return frozenset(k for k, t in self._tiles.items() if t is not None)

    def water_tile_keys(self) -> tuple[tuple[int, int], ...]:
        """The 1° tiles :meth:`water_geometry` reads TODAY (every tile the
        frame has touched, cold or warm) — the part of its answer that
        grows as a build samples further out, so a memo of a water read
        keys on it (``planar/zones.shore_region``)."""
        return tuple(sorted(self._tiles))

    def tile_of_many(self, xs: np.ndarray, ys: np.ndarray) -> list[tuple[int, int]]:
        """The 1° tile key of every frame point."""
        lon, lat = self._inv.transform(np.asarray(xs, dtype=np.float64),
                                       np.asarray(ys, dtype=np.float64))
        return list(zip(np.floor(np.asarray(lat)).astype(int).tolist(),
                        np.floor(np.asarray(lon)).astype(int).tolist()))

    def z_many(self, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
        lon, lat = self._inv.transform(np.asarray(xs, dtype=np.float64),
                                       np.asarray(ys, dtype=np.float64))
        lon, lat = np.asarray(lon), np.asarray(lat)
        out = np.full(lat.shape, np.nan)
        tl = np.floor(lat).astype(int)
        tn = np.floor(lon).astype(int)
        keys = sorted(set(zip(tl.tolist(), tn.tolist())))
        if len(keys) == 1:              # one tile: every point is its read (no mask)
            tile = self.tile(*keys[0])
            if tile is not None:
                out[...] = tile.sample(lat, lon)
            return out
        for key in keys:
            tile = self.tile(*key)
            if tile is None:
                continue
            m = (tl == key[0]) & (tn == key[1])
            out[m] = tile.sample(lat[m], lon[m])
        return out

    def fine_many(self, xs: np.ndarray, ys: np.ndarray,
                  max_pixel_m: float) -> np.ndarray:
        """Whether a baked inset of ANY airport whose source pixel is
        ``max_pixel_m`` or finer covers each frame point (its sidecar's
        delivered box) -- quality elevation there (RULINGS 2026-11-13i,
        ``airport/terrain_model``)."""
        lon, lat = self._inv.transform(np.asarray(xs, dtype=np.float64),
                                       np.asarray(ys, dtype=np.float64))
        lon, lat = np.asarray(lon), np.asarray(lat)
        out = np.zeros(lat.shape, dtype=bool)
        for key in sorted(set(zip(np.floor(lat).astype(int).tolist(),
                                  np.floor(lon).astype(int).tolist(), strict=True))):
            for w, s, e, n in self._fine_boxes(key, float(max_pixel_m)):
                out |= (lon >= w) & (lon <= e) & (lat >= s) & (lat <= n)
        return out

    def _fine_boxes(self, key: tuple[int, int], max_pixel_m: float) -> list:
        """The ``(w, s, e, n)`` boxes of tile ``key``'s baked insets with a
        source pixel of ``max_pixel_m`` or finer (memoised per tile)."""
        memo = self.__dict__.setdefault("_fine_box_memo", {})
        if (key, max_pixel_m) in memo:
            return memo[(key, max_pixel_m)]
        t = self.tile(*key)
        boxes = []
        for e in (t.inset_provenance if t is not None else ()):
            if not isinstance(e, dict):
                continue
            px, _note = self._entry_pixel_m(e)
            path = str(e.get("path") or "")
            if px is None or px > max_pixel_m or not path.endswith(".tif"):
                continue
            try:
                with open(path[:-4] + ".json", "r", encoding="utf-8") as handle:
                    meta = json.load(handle)
                box = (meta.get("delivered_bounding_box_wgs84")
                       or meta.get("bounding_box_wgs84"))
                boxes.append(tuple(float(v) for v in box[:4]))
            except (OSError, ValueError, TypeError, IndexError, AttributeError):
                continue
        memo[(key, max_pixel_m)] = boxes
        return boxes

    # ── THE WATER WITNESS (owner RULINGS 2026-09-09m; 09o (1)) ──────
    def water_many(self, xs: np.ndarray, ys: np.ndarray
                   ) -> tuple[np.ndarray, np.ndarray]:
        """``(is_water, level_m)`` at frame points — ``level_m`` is NaN
        off water.  THE one water read of the v2 engine: the zone rings
        and gap interior (``constraints/water.py``), the flat-site datum
        region (``airport/flat_site.py``) and, next round, the shore
        bank (``emit/bank.py`` — it is already handed this ``dem``) all
        come here.  See :class:`TileWater` for the level rule."""
        lon, lat = self._inv.transform(np.asarray(xs, dtype=np.float64),
                                       np.asarray(ys, dtype=np.float64))
        lon, lat = np.atleast_1d(np.asarray(lon)), np.atleast_1d(np.asarray(lat))
        wet = np.zeros(lat.shape, dtype=bool)
        level = np.full(lat.shape, np.nan)
        if lat.size == 0:
            return wet, level
        tl = np.floor(lat).astype(int)
        tn = np.floor(lon).astype(int)
        for key in sorted(set(zip(tl.tolist(), tn.tolist()))):
            w = self.water(*key)
            if w is None or not w.polys:
                continue
            m = (tl == key[0]) & (tn == key[1])
            idx = w.index_of(lat[m], lon[m])
            hit = idx >= 0
            if not hit.any():
                continue
            sub_w = np.zeros(idx.shape, dtype=bool)
            sub_l = np.full(idx.shape, np.nan)
            sub_w[hit] = True
            baked = self.tile(*key)
            sampler = (baked.sample if baked is not None
                       else (lambda la, lo: np.zeros(np.shape(la))))
            for j in sorted(set(idx[hit].tolist())):
                sub_l[idx == j] = w.level_of(int(j), sampler)
            wet[m] = sub_w
            level[m] = sub_l
        return wet, level

    def sea_geometry(self, bounds: tuple[float, float, float, float] | None = None):
        """§37 (11) (1) / §34 (12) (2) THE SHORE (owner RULINGS 2026-09-15f
        item 2): the SEA polygons alone, as frame geometry — the
        coastline partition's own product (``TileWater.kinds == "sea"``),
        never an inland body.

        The shore law is about THE COAST: its level is the tile's sea
        (``SEAWALL_SEA_LEVEL_M``), its wall is the mesh's Round 7 / R17-3
        seawall breakline, and the owner's words are "a taxiway in the
        water".  An inland canal or retention basin keeps the 09-09m
        WATER DATUM instead — the ground stands over it and is PINNED to
        its own median level — so the two laws never contend for one
        polygon."""
        return self.water_geometry(bounds, sea_only=True)

    def water_geometry(self, bounds: tuple[float, float, float, float] | None = None,
                       sea_only: bool = False):
        """The water polygons AS FRAME GEOMETRY (metres), unioned — for
        the passes that cut a REGION rather than sample points (the
        flat-site datum region, and next round's level rings).  ``None``
        when no water is claimed over ``bounds``."""
        import shapely
        from shapely.geometry import box
        from shapely.ops import unary_union
        lat0, lon0 = self.frame.origin
        keys = sorted(self._tiles) or [(int(math.floor(lat0)), int(math.floor(lon0)))]
        clip = None if bounds is None else box(*bounds)
        window = None if bounds is None else self._water_window(bounds)
        # issue #1408: each polygon ENTERS this frame once per witness,
        # however many times the passes ask (the flat-site cut asks twice)
        memo = self.__dict__.setdefault("_entered_water", {})
        out = []
        for key in keys:
            w = self.water(*key)
            if w is None or not w.polys:
                continue
            seen, entered = memo.get(key, (None, None))
            if seen is not w:
                entered = {}
                memo[key] = (w, entered)
            for i in self._water_candidates(w, window):
                p, kind = w.polys[i], w.kinds[i]
                if sea_only and kind != "sea":
                    continue
                q = entered.get(i)
                if q is None:
                    # §46 (4) (a) / (9) row 16: the ENTRY projection, at
                    # the frame's ONE derivation site.  Scalar, because
                    # the quantum lives there and a vectorised copy of
                    # ``round(x / q) * q`` beside it would be the second
                    # spelling §46 exists to remove — the same reason
                    # ``airport/load._vector_to_xy`` stopped building its
                    # own transformer (RULINGS 2026-09-17d).
                    q = shapely.transform(p, lambda c: _entered(c, self._enter,
                                                                w.lon, w.lat))
                    entered[i] = q
                if clip is not None:
                    if not q.intersects(clip):
                        continue
                    q = q.intersection(clip)
                if not q.is_empty:
                    out.append(q)
        if not out:
            return None
        u = unary_union(out)
        return None if u.is_empty else u

    def _water_window(self, bounds) -> tuple[float, float, float, float] | None:
        """The lat/lon box ``(minlon, minlat, maxlon, maxlat)`` the frame
        box ``bounds`` can be reached from (issue #1408): its densified
        outline taken back through the inverse projection, grown by
        :data:`_WATER_WINDOW_PAD_DEG`.  ``None`` (read every polygon)
        when there is no inverse or it is not finite."""
        x0, y0, x1, y1 = (float(v) for v in bounds)
        t = np.linspace(0.0, 1.0, 33)
        xs = np.concatenate([x0 + (x1 - x0) * t, np.full(33, x1),
                             x1 - (x1 - x0) * t, np.full(33, x0)])
        ys = np.concatenate([np.full(33, y0), y0 + (y1 - y0) * t,
                             np.full(33, y1), y1 - (y1 - y0) * t])
        inv = getattr(self, "_inv", None)
        if inv is None:                         # a bare test double
            return None
        lon, lat = inv.transform(xs, ys)
        lon, lat = np.asarray(lon, float), np.asarray(lat, float)
        if not (np.isfinite(lon).all() and np.isfinite(lat).all()):
            return None
        pad = _WATER_WINDOW_PAD_DEG
        return (float(lon.min()) - pad, float(lat.min()) - pad,
                float(lon.max()) + pad, float(lat.max()) + pad)

    @staticmethod
    def _water_candidates(w: "TileWater", window) -> list[int]:
        """Indices of ``w``'s polygons, IN ORDER, that may reach
        ``window`` (every one when ``window`` is ``None``).  Dropping the
        rest changes nothing: :meth:`water_geometry` would project them
        only to find they miss the clip (issue #1408)."""
        n = len(w.polys)
        if window is None:
            return list(range(n))
        b = w.bounds_ll()
        minx, miny = b[:, 0] + w.lon, b[:, 1] + w.lat
        maxx, maxy = b[:, 2] + w.lon, b[:, 3] + w.lat
        wide = ((maxx - minx) > _WATER_WINDOW_SPAN_DEG) \
            | ((maxy - miny) > _WATER_WINDOW_SPAN_DEG)
        meets = (maxx >= window[0]) & (minx <= window[2]) \
            & (maxy >= window[1]) & (miny <= window[3])
        return np.flatnonzero(wide | meets).tolist()

    def is_water_many(self, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
        return self.water_many(xs, ys)[0]

    def is_water(self, x: float, y: float) -> bool:
        return bool(self.water_many(np.array([x]), np.array([y]))[0][0])

    def water(self, lat: int, lon: int) -> "TileWater | None":
        """This tile's witness, read once (``None`` when the core cannot
        be reached at all — never a download)."""
        key = (int(lat), int(lon))
        if key in self._water:
            return self._water[key]
        w = None
        try:
            if not self.core_hosted:
                self._ensure_core_path()
            import O4_Config_Utils as CFG
            import O4_Vector_Map as VMAP
            t = CFG.Tile(key[0], key[1], "")
            t.read_from_config()
            sea, inland = VMAP.cached_tile_water(t)
            w = TileWater(key[0], key[1], sea, inland)
            self._out(f"  [dem] water witness {hgt_name(*key)}: "
                      f"{w.n_sea} sea + {w.n_inland} inland polygon(s)"
                      + ("" if w.has_data else " — NO cached layer, no water claimed"))
        except Exception as error:                          # pragma: no cover
            self._out(f"  [dem] water witness {hgt_name(*key)} UNAVAILABLE "
                      f"({type(error).__name__}: {error}) — no water claimed")
            w = None
        self._water[key] = w
        return w

    def shore(self, lat: int, lon: int) -> list:
        """§39 (i) THE ONE WITNESS (owner RULINGS 2026-09-13cg): the SHORE
        LINEWORK the mesh will constrain on this tile, in tile-relative
        degrees — ``O4_Vector_Map.cached_constrained_shore``, the same
        products ``include_sea`` / ``include_water`` encode, never a
        second derivation.  Read once; ``[]`` when the core cannot be
        reached or nothing is cached (never a download)."""
        key = (int(lat), int(lon))
        if key in self._shore:
            return self._shore[key]
        lines: list = []
        try:
            if not self.core_hosted:
                self._ensure_core_path()
            import O4_Config_Utils as CFG
            import O4_Vector_Map as VMAP
            t = CFG.Tile(key[0], key[1], "")
            t.read_from_config()
            lines = list(VMAP.cached_constrained_shore(t))
            self._out(f"  [dem] shore witness {hgt_name(*key)}: "
                      f"{len(lines)} constrained chain(s) (§39 (i))")
        except Exception as error:                          # pragma: no cover
            self._out(f"  [dem] shore witness {hgt_name(*key)} UNAVAILABLE "
                      f"({type(error).__name__}: {error}) — no shore claimed")
            lines = []
        self._shore[key] = lines
        return lines

    def water_state(self) -> dict:
        """Provenance: what the witness read, per tile."""
        return {hgt_name(*k): (v.state() if v is not None else None)
                for k, v in sorted(self._water.items())}

    # ── composition ─────────────────────────────────────────────────
    def _check_corpus(self) -> None:
        """The core resolves ``Elevation_data`` from ITS data root; v2's
        ``elevation_root`` must be the same corpus (a private one is a
        second measurement frame — refused, RULINGS ``e9daef5``)."""
        if not self.core_hosted:
            self._ensure_core_path()
        import O4_File_Names as FNAMES
        core = os.path.realpath(FNAMES.Elevation_dir)
        ours = os.path.realpath(self.elevation_root)
        self.provenance["core_elevation_dir"] = core
        if core != ours:
            raise ColdDemFrame(
                f"production frame: the core's Elevation_data ({core}) is not "
                f"the given elevation_root ({ours}) — two corpora, refused")

    @staticmethod
    def _ensure_core_path() -> None:
        """The core on ``sys.path`` with ITS data root = this engine tree
        (the core resolves the root from the cwd; the CLI runs from
        ``src/``).  Set before ``O4_Config_Utils`` captures the paths."""
        if os.path.realpath(os.getcwd()) != os.path.realpath(ENGINE_DIR):
            raise ColdDemFrame(
                f"production frame: the core resolves its bundled resources "
                f"(Providers/, Utils/) from the cwd, which must be the engine "
                f"root {ENGINE_DIR} (cwd is {os.getcwd()}); the v2 CLIs chdir "
                f"there — a library caller must too")
        for d in (str(ENGINE_DIR / "src"), str(ENGINE_DIR / "Providers")):
            if d not in sys.path:
                sys.path.append(d)
        import O4_File_Names as FNAMES
        if os.path.realpath(FNAMES.current_data_root()) != os.path.realpath(ENGINE_DIR):
            if "O4_Config_Utils" in sys.modules:
                raise ColdDemFrame("production frame: the core was imported with "
                                   f"data root {FNAMES.current_data_root()} != "
                                   f"{ENGINE_DIR}; cannot re-point it")
            FNAMES.set_data_root(str(ENGINE_DIR))

    def tile(self, lat: int, lon: int) -> _BakedTile | None:
        key = (lat, lon)
        if key not in self._tiles and key in (handed := self.__dict__.get("_handed", {})):
            self._tiles[key], notes = handed[key]
            self.provenance.update(notes)
        if key not in self._tiles:
            if self.__dict__.get("_seeded_only"):
                return None                     # DEM prep: the host tile only
            self._tiles[key] = self._compose(lat, lon)
        return self._tiles[key]

    def adopt_composed(self, tiles: "dict[tuple[int, int], tuple]") -> None:
        """Tiles ANOTHER process of this build composed (``dem_shared.
        hand_over``): each is taken at this DEM's first read of it, where it
        would have been composed -- never earlier, so :meth:`warm_tiles` and
        :meth:`water_tile_keys` answer as they always did (#2321)."""
        self.__dict__.setdefault("_handed", {}).update(tiles)

    def _core_tile(self, lat: int, lon: int) -> _t.Any:
        """The core's ``Tile`` for one cell, its cfg read — the inset mode
        :meth:`_expects_inset` judges comes from it, so it is resolved
        BEFORE the first frame check (§A.6: a patched-but-not-inset
        airport is lawful on the base raster, never a cold frame)."""
        if not self.core_hosted:
            self._ensure_core_path()
        import O4_Config_Utils as CFG
        tile = CFG.Tile(lat, lon, "")
        tile.read_from_config()
        return tile

    def _compose(self, lat: int, lon: int) -> _BakedTile | None:
        tile = self._core_tile(lat, lon)
        expects_inset = self._expects_inset(tile)
        state, problems = frame_state(self.elevation_root, self.osm_root,
                                      lat, lon, self.icao,
                                      expects_inset=expects_inset)
        stem = state["tile_stem"]
        # ``_warm_tile`` / ``_may_warm`` are DELETED (spec §C.6, RULINGS
        # 2026-09-18b): the silent neighbour warm inside the auto-patch POOL
        # CHILD is what spent ~3 h on tile +38-010 fetching 17 never-asked-for
        # insets with no progress reaching the app.  Warming is now an
        # explicit, main-process act after an explicit user choice
        # (``O4_Vector_Map.ensure_tile_frame``, §D).  The owner's 2026-09-10
        # ruling it implemented is honoured there, not here.
        if problems and not self._is_declared(lat, lon):
            # CLASS M FAR SIDE — CONTEXT ONLY (§C.1, owner Q2 answer (a);
            # the coupling this admits is MEASURED and ACCEPTED, RULINGS
            # 2026-09-18h).  This cell carries no emitted airside of ours;
            # it is read for far-field context and for the far edge of a cut
            # seam band.  Never fetched, never a refusal: warm ⇒ compose as
            # usual; cold ⇒ whatever the base raster says; no base raster ⇒
            # None ⇒ ``z_many`` NaN ⇒ ``v.dem_z is None`` ⇒ ``seam_pins``
            # skips the vertex (no pin invented from nothing).
            note = ", ".join(problems)
            self.provenance[f"context_only:{stem}"] = note
            self._out(f"  [dem] production frame {stem} is NOT this build's "
                      f"tile and was not declared by a boundary choice — "
                      f"reading it CONTEXT-ONLY from disk, fetching nothing "
                      f"({note})")
            if not state["base_raster_present"]:
                self.provenance[f"tile:{stem}"] = "ABSENT"
                return None
        elif problems:
            self._degrade(stem, problems, state)
            if not state["base_raster_present"]:
                self.provenance[f"tile:{stem}"] = "ABSENT"
                return None
        import O4_OSM_Utils as OSM
        import O4_Vector_Map as VMAP
        # The install THIS build was handed: flat-site classification inside
        # the prep reads apt.dat/CIFP from it (a lane cfg ships both empty).
        tile.auto_patch_xplane_root = self.xplane_root
        # #2321: the origin tiles this build holds were decided already; the
        # flat-site pass of a neighbour reads those records instead of
        # composing the whole origin tile again.
        tile.flat_site_origin_decisions = {
            k: t.flat_site_decisions for k, t in self._tiles.items()
            if t is not None and t.flat_site_decisions}
        dico = {}
        if state["airports_layer_present"]:
            layer = OSM.OSM_layer()
            OSM.OSM_queries_to_OSM_layer(VMAP.AIRPORTS_QUERIES, layer, lat, lon,
                                         ["all"], cached_suffix="airports")
            dico = VMAP.build_airports_dico(tile, layer)
        # THE PER-AIRPORT INSET CHECK, which needs the dico the first
        # frame_state call above could not have (the airports layer is
        # one of the things it judges).  A MISSING or STALE inset for
        # THIS airport is a cold frame exactly like a missing directory —
        # on a DECLARED tile.  Since the inset set follows its own
        # selection (spec §A.4), the box is only REQUIRED when the inset
        # mode admits this airport; a patched-but-not-inset airport solves
        # on the base raster and that is lawful, not cold (§A.6).
        required_box = (self._required_inset_box(tile, dico)
                        if expects_inset else None)
        self.provenance["inset_selection"] = (
            "mode=%s admitted=%s"
            % (_inset_mode_of(tile), expects_inset))
        self._required_boxes[(lat, lon)] = required_box
        if required_box is not None:
            seen = set(problems)
            (state, problems) = frame_state(self.elevation_root, self.osm_root,
                                            lat, lon, self.icao, required_box,
                                            expects_inset=expects_inset)
            fresh = [p for p in problems if p not in seen]
            if fresh and not self._is_declared(lat, lon):
                self.provenance[f"context_only:{stem}"] = ", ".join(fresh)
            elif fresh:
                self._degrade(stem, fresh, state)
        # Issue #1743: from the CACHE only — a cell the tile build read
        # from a fallback source is read from it again, and the configured
        # source is not asked (no fetch in the pool child, §C.6).
        from elevation_access import base_fallback
        with base_fallback.cached_reads_only():
            dem = VMAP.compose_tile_dem_from_disk(tile, dico,
                                                  write_alt_file=False)
        self._record_base_fallback(stem, state)
        return self._bake(lat, lon, dem, stem, state, tile=tile,
                          airports_smoothed=len(dico), how="composed")

    def _required_inset_box(self, tile: _t.Any, dico: dict) -> tuple | None:
        """This airport's required inset extent, from the ENGINE's own
        arithmetic (``_airport_bounding_boxes``) — boundary bounds plus
        ``airport_elevation_inset_margin_m``.  ``None`` when the airports
        layer gave no boundary for it, which is not a cold frame: there
        is then nothing to require."""
        if not dico:
            return None
        try:
            import O4_Airport_Elevation_Insets as INSETS
            boxes = INSETS._airport_bounding_boxes(tile, dico)
        except Exception:
            return None
        wanted = self.icao.upper()
        for key, box in boxes.items():
            if str(key).upper() == wanted:
                return box
        return None

    def _is_declared(self, lat: int, lon: int) -> bool:
        """Is this cell one this build OWNS or was told to warm?

        The airport's own cell always is.  A neighbour is declared only by
        an explicit boundary choice (§C.3 ``"neighbour"``).  Everything
        else is class-M far side: context-only, never a refusal.
        """
        return (int(lat), int(lon)) in self.declared_tiles

    def _inset_selection_provenance(self, tile: _t.Any) -> str:
        return "mode=%s admitted=%s" % (_inset_mode_of(tile),
                                        self._expects_inset(tile))

    def _expects_inset(self, tile: _t.Any) -> bool:
        """Does the INSET selection admit this airport on this tile?

        §A.6 patch∖inset: an airport that is patched but outside the inset
        selection solves on the base raster WITHOUT meter-class data.  That
        is lawful — it is every no-coverage airport today — so a missing
        inset for it is not a frame problem and must not refuse or warm.
        """
        try:
            return mode_admits(self.icao.upper(), resolved_inset_mode(tile))
        except Exception:                                # pragma: no cover
            return True

    def _adopt(self, lat: int, lon: int, dem: _t.Any) -> _BakedTile | None:
        """A seeded (host-prepared) tile raster: the same checks and the
        same provenance record as a lazy composition, minus the
        composition — the host's cfg values ride on the DEM object where
        it carries them.  The inset mode is the host tile's cfg, read the
        way :meth:`_compose` reads it (§A.6, issue #1352: without it a
        patched-but-not-inset airport refused as a COLD frame)."""
        expects_inset = self._expects_inset(self._core_tile(lat, lon))
        state, problems = frame_state(self.elevation_root, self.osm_root,
                                      lat, lon, self.icao,
                                      expects_inset=expects_inset)
        stem = state["tile_stem"]
        if problems:
            self._degrade(stem, problems, state)
        self._record_base_fallback(stem, state)
        return self._bake(lat, lon, dem, stem, state, tile=None,
                          airports_smoothed=None, how="host-seeded")

    def _record_base_fallback(self, stem: str, state: dict) -> None:
        """Name a base cell read from a fallback source on the provenance
        (issue #1743) — a key only such a frame carries."""
        if state.get("base_raster_fallback"):
            self.provenance[f"base:{stem}"] = (
                f"{state['base_raster_fallback']} {state['base_raster']}")

    def _bake(self, lat: int, lon: int, dem: _t.Any, stem: str, state: dict, *,
              tile: _t.Any, airports_smoothed: int | None, how: str) -> _BakedTile:
        arr = getattr(dem, "alt_dem", None)
        if arr is None or not arr.size or not np.any(arr):
            raise ColdDemFrame(f"production frame for {stem} is IDENTICALLY ZERO "
                               f"or empty — the base raster is missing")
        baked = list(getattr(dem, "airport_inset_provenance", None) or [])
        mine = [b for b in baked if str(b.get("icao", "")).upper() == self.icao.upper()]
        # THE BAKE'S OWN DECLARED DECLINATIONS (2026-09-18, LSGP/LSGY).
        # An inset holding < INSET_MIN_VALID_FRAC valid pixels is not
        # baked; the bake says so in its own line and records it on
        # ``airport_inset_nodata_refusals``.  That is a KNOWN, DECLARED
        # state — the opposite of the 2026-08-07 class this check
        # exists for, which is a bake that dropped a VALID inset and
        # said nothing.  So the check consults the RECORD instead of
        # re-inferring from the file's existence: LSGP's empty
        # swissALTI3D raster took the whole +46+006 tile down in app
        # 1.0.351 while the same build printed the declination.
        declined = [d for d in (getattr(dem, "airport_inset_nodata_refusals",
                                        None) or [])
                    if str(d.get("icao", "")).upper() == self.icao.upper()]
        if state["airport_inset"] and not mine and not declined:
            self._degrade(stem, [f"the bake reports NO inset for {self.icao} while "
                                 f"{state['airport_inset']} exists — the prep "
                                 f"degraded silently (2026-08-07 class)"])
        elif declined and not mine:
            self._out(f"  [dem] {self.icao}: the inset on disk is DECLARED EMPTY "
                      f"and was NOT baked ("
                      + "; ".join(f"{d.get('path') or d.get('provider')} "
                                  f"nodata {float(d.get('nodata_fraction', 1.0)):.4f}"
                                  for d in declined)
                      + f") — this airport solves on the BASE DEM.  Re-fetch it "
                        f"deliberately: --refresh-data dem")
        if state.get("airport_inset_declared_empty"):
            # The frame check's own wording of the same fact, kept on the
            # provenance so an arm can be read back without the log.
            self.provenance[f"inset_declared_empty:{stem}"] = \
                state["airport_inset_declared_empty"]
        self.provenance[f"tile:{stem}"] = (
            f"{how}: grid {dem.nxdem}x{dem.nydem}, baked_query={dem.baked_query_active}, "
            f"airports_smoothed={airports_smoothed if airports_smoothed is not None else '?'}, "
            f"insets=" + ",".join(f"{b.get('icao')}:{b.get('provider')}" for b in baked)
            + (", nodata_refused=" + ",".join(
                f"{d.get('icao')}:{os.path.basename(str(d.get('path', '?')))}"
                for d in declined) if declined else ""))
        # THE APPROACH RINGS (ring spec §3.2, consumer census row 7):
        # what the bake actually put under the inset box, carried on the
        # provenance as ``rings:<stem>`` beside ``tile:<stem>`` so an arm
        # can be read back without the log -- and ABSENT (never a key
        # that lies) when the tile has no ring plan.
        rings = getattr(dem, "approach_ring_provenance", None)
        if isinstance(rings, dict) and rings.get("layers"):
            self.provenance[f"rings:{stem}"] = (
                "plan " + str(rings.get("plan_stamp")) + ": "
                + ", ".join(
                    f"ring{entry.get('ring')}@{entry.get('class_m')}m"
                    f":{'/'.join(entry.get('providers') or [])}"
                    f":{entry.get('cells')}cell"
                    f":feather{int(entry.get('feather_m') or 0)}m"
                    for entry in rings["layers"]))
            self._out(f"  [dem] approach rings {stem}: "
                      f"{self.provenance[f'rings:{stem}']}")
        # #2089: an inset shifted onto its runway thresholds (or refused
        # one) is named on the provenance, never silent.
        for b in baked:
            correction = b.get("threshold_correction") or {}
            if correction.get("status"):
                self.provenance[f"correction:{stem}:{b.get('icao')}"] = (
                    f"{correction['status']} {correction.get('model') or ''} "
                    f"applied_m={correction.get('applied_m')}").replace("  ", " ")
        self._record_inset_boxes(lat, lon, baked)
        if tile is not None:
            for k in ("apt_smoothing_pix", "apt_smoothing_auto", "working_grid_arc_seconds",
                      "airport_elevation_insets", "airport_elevation_inset_feather_m",
                      "elevation_level", "approach_rings", "custom_dem",
                      "fill_nodata"):
                value = getattr(tile, k, "")
                if k in _MODE_VALUED_KEYS:
                    value = normalize_mode(value, k)   # spec §A.5, row 26
                self.provenance[f"cfg:{k}"] = str(value)
            for k in ("coastline_elevation_level", "coastline_detail_near_m",
                      "coastline_detail_mid_m", "coastline_detail_far_m"):
                coast = str(getattr(tile, k, "auto"))
                if coast != "auto":   # named only off its default (new keys)
                    self.provenance[f"cfg:{k}"] = coast
        self._out(f"  [dem] production frame {stem}: {self.provenance[f'tile:{stem}']}")
        overlay = getattr(dem, "tile_overlay_provenance", None)
        # a host's raster is copied: the host may still write to its own
        arr = arr if tile is not None else arr.copy()
        return _BakedTile(lat, lon, arr, dem.x0, dem.x1, dem.y0, dem.y1,
                          inset_provenance=baked,
                          flat_site_provenance=list(
                              getattr(dem, "synthetic_flat_site_provenance", None) or []),
                          overlay_provenance=overlay if isinstance(overlay, dict) else None,
                          flat_site_decisions=getattr(dem, "flat_site_decisions", None))

    @staticmethod
    def _box_text(box) -> str:
        return ",".join(f"{float(v):.6f}" for v in box) if box else "?"

    def _record_inset_boxes(self, lat: int, lon: int, baked: list) -> None:
        """Record, per BAKED inset of THIS airport, the three boxes and the
        scenery packs that served its mask — ADDITIVE frame metadata
        (owner ruling 3, conditional on digest neutrality).

        It buys COMPARABILITY between arms, not the re-cut test: the
        engine consults the manifest, never ``frame.json``.  Written as
        STRING values under ``inset:<ICAO>:<provider>``, the shape every
        other key in this dict already has, so no consumer sees a new
        type.  Proven not to move the artifact-ledger corpus stamp or the
        law-tables digest (``tests/test_harness.py``
        ``..._never_moves_a_frame_identity``): the stamp hashes
        ``dem_cache_before``, ``data_mounts`` and ``dem_frame_effective``,
        and this is none of them.

        Best-effort throughout: the frame record must never be the thing
        that fails a build.
        """
        required = self._required_boxes.get((lat, lon))
        for record in baked:
            icao = str(record.get("icao", ""))
            if icao.upper() != self.icao.upper():
                continue
            provider = str(record.get("provider", "?"))
            try:
                import O4_Airport_Elevation_Insets as INSETS
                import O4_File_Names as FNAMES
                path = FNAMES.airport_inset_dem(lat, lon, icao, provider)
                requested = INSETS.requested_inset_bounding_box(
                    lat, lon, icao, provider)
                delivered = INSETS.delivered_inset_bounding_box(path)
                packs = INSETS.recorded_footprint_packs(
                    lat, lon, icao, provider)
            except Exception:
                continue
            self.provenance[f"inset:{icao}:{provider}"] = (
                f"required={self._box_text(required)} "
                f"requested={self._box_text(requested)} "
                f"delivered={self._box_text(delivered)} "
                f"footprint_packs={'|'.join(packs) if packs else '?'}")

    def _degrade(self, stem: str, problems: list[str],
                 state: dict | None = None) -> None:
        text = "\n  - ".join(problems)
        if not self.allow_degraded:
            # §C.6: nothing in the pool child warms any more, so the only
            # "we tried" this can report is an attempt ``ensure_tile_frame``
            # (§D, main process, after an explicit boundary choice) recorded
            # on the provenance.
            tried = self.provenance.get(f"warmed:{stem}")
            hint = (f"The build TRIED to warm it ({tried}) — check the "
                    f"network / Overpass and the engine log, then rebuild."
                    if tried else
                    "Warm the shared cache (build_airport.py --refresh-data ...), or pass "
                    "--allow-degraded-dem to measure in the degraded frame KNOWINGLY "
                    "(recorded in the provenance; authorises NO write).")
            refusal = ColdDemFrame(
                f"REFUSING: the production DEM frame for {stem} is COLD:\n  - {text}\n{hint}")
            refusal.failure_code = cold_frame_code(state or {}, tried)
            raise refusal
        prev = self.provenance.get("degraded", "")
        self.provenance["degraded"] = (prev + "; " if prev else "") + f"{stem}: " + \
            " | ".join(problems)
        self._out(f"  [dem] DEGRADED production frame {stem} (accepted by flag): {text}")


def load_production_dem(frame: Frame, icao: str, elevation_root: str,
                        osm_root: str, xplane_root: str, *,
                        allow_degraded: bool = False,
                        out: _t.Callable[[str], None] = print,
                        seed_tiles: _t.Mapping[tuple[int, int], _t.Any] | None = None,
                        core_hosted: bool = False) -> ProductionDem:
    """The production sampler, with the origin tile composed eagerly so a
    cold frame refuses at load time, not mid-planar-build (a seeded
    origin tile is adopted instead — see ``Inputs.production_dem_tiles``)."""
    dem = ProductionDem(frame, icao, elevation_root, osm_root, xplane_root,
                        allow_degraded=allow_degraded, out=out,
                        seed_tiles=seed_tiles, core_hosted=core_hosted)
    lat, lon = frame.origin
    dem.tile(int(math.floor(lat)), int(math.floor(lon)))
    return dem
