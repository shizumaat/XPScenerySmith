"""THE LIDAR SHORELINE: inside a 1 m-class coastline band the lidar, not
OSM, says where the water starts (#2328, spec
``docs/specs/lidar-shoreline-spec.md``).

ONE product per build, derived once in DEM prep right after the band is
ensured (:func:`ensure_lidar_shoreline`), and applied by the tree's two
coastline readers (``O4_Vector_Map.include_sea`` and
``cached_coastline_multilinestring``) to the vetted OSM line
(:func:`apply_lidar_shoreline`), so the mesh's constrained divider, the
sea seeds, the §39 shore witness, the band's shore fill, the water masks
and the sea-leak guard read ONE water edge.

The product is two tile-relative polygons: ``to_sea`` (OSM land the lidar
sees as sea) and ``to_land`` (OSM sea the lidar sees as land).  Only
ground within :data:`REACH_M` of the OSM coastline and of valid lidar
changes -- at aerodromes too (owner 2026-11-29: the more accurate shore
wherever 1 m lidar meets it) -- and a lidar sea candidate turns to sea
only when it is open to OSM's sea (a nodata hole on land stays land).
A band cell served by a SURFACE model (a property its provider's
definition declares) gives heights only: the water edge there is OSM's
(RULINGS 2026-11-30a; :func:`_sets_the_shore`).
The product exists before the airport patch reads the coast, and its
geometry keys every patch's DEM fingerprint (:func:`product_identity`).
"""

from __future__ import annotations

import hashlib
import json
import math
import os

import numpy
import O4_Coast_Rocks as ROCKS
import O4_Geo_Utils as GEO
import O4_Rock_Mesh as ROCK_MESH
import O4_UI_Utils as UI
from scipy import ndimage
from shapely import geometry, ops, wkb
from shapely.affinity import translate
from shapely.geometry.polygon import orient

POSTING_M = 2.0          # the decimated read of each band cell
FINE_M = 5.0             # band cells at or below this answer (owner 2026-11-29: 5 m)
REACH_M = 60.0           # OSM-vs-lidar p5..p95 is -20..+27 m (spec §3.2)
MIN_LAND_M2 = 400.0      # a lidar "island" inside OSM sea below this: noise
SIMPLIFY_M = 2.0         # the posting (+22-160: 13,864 nodes; 51,324 at 1 m)
LAND_ABOVE_M = 0.0       # the band's own vertical datum: 0 m is the sea
PRODUCT_NAME = "lidar_shoreline.json"
PRODUCT_VERSION = 3      # 3: no surface-model cells (RULINGS 2026-11-30a)
_MEMOS = ("_lidar_shoreline", "_water_datum_layers", "_shore_sea_wkt",
          "_constrained_shore")


def _classify(values, valid, osm_sea, near_coast, posting_m, rocks=None):
    """``(to_sea, to_land)`` boolean grids for one band cell (spec §3).
    ``rocks``: cells that are land whatever the lidar's reach (spec §6)."""
    land = valid & (values > LAND_ABOVE_M)
    if rocks is not None:
        land |= rocks
    if valid.any():
        near_valid = ndimage.distance_transform_edt(~valid) * posting_m
        near_valid = near_valid <= REACH_M
    else:
        near_valid = numpy.zeros_like(valid)
    reach = near_coast & near_valid
    candidate = reach & ~land
    labels, count = ndimage.label(candidate)
    open_to_sea = numpy.zeros(count + 1, dtype=bool)
    open_to_sea[numpy.unique(labels[candidate & osm_sea])] = True
    open_to_sea[0] = False
    to_sea = open_to_sea[labels] & ~osm_sea
    lidar_land = land & reach
    labels, count = ndimage.label(lidar_land)
    sizes = numpy.bincount(labels.ravel(), minlength=count + 1)
    big = sizes * posting_m * posting_m >= MIN_LAND_M2
    big[0] = False
    to_land = big[labels] & osm_sea
    return to_sea, to_land


def _sea_to_coastline(sea):
    """A tile-relative sea (Multi)Polygon as a coastline MultiLineString in
    OSM's convention -- land on the left; island rings CCW, interior seas
    CW; open lines ending on the tile frame -- so
    ``O4_Vector_Map.sea_area_from_coastline`` rebuilds that sea."""
    sea = sea.intersection(geometry.box(0.0, 0.0, 1.0, 1.0))
    lines = []
    for polygon in getattr(sea, "geoms", [sea]):
        if polygon.geom_type != "Polygon" or polygon.is_empty:
            continue
        polygon = orient(polygon, 1.0)
        coords = list(polygon.exterior.coords)[::-1]   # sea on the right
        lines.extend(_runs_off_frame(coords))
        for interior in polygon.interiors:
            lines.append(geometry.LineString(list(interior.coords)[::-1]))
    return geometry.MultiLineString(lines)


def _on_frame(a, b, eps=1e-9):
    return any(
        abs(a[axis] - edge) < eps and abs(b[axis] - edge) < eps
        for axis in (0, 1) for edge in (0.0, 1.0))


def _runs_off_frame(coords):
    """The closed ring ``coords`` cut where it runs along the tile frame:
    the ring itself when it never does, else the pieces between."""
    segments = len(coords) - 1
    framed = [_on_frame(coords[i], coords[i + 1]) for i in range(segments)]
    if not any(framed):
        return [geometry.LineString(coords)]
    start = framed.index(True)
    runs, run = [], []
    for step in range(1, segments + 1):
        i = (start + step) % segments
        if framed[i]:
            if len(run) > 1:
                runs.append(geometry.LineString(run))
            run = []
            continue
        if not run:
            run = [coords[i]]
        run.append(coords[i + 1])
    if len(run) > 1:
        runs.append(geometry.LineString(run))
    return runs


def _merged_sea(osm_sea, to_sea, to_land):
    """``(sea_osm ∪ to_sea) − to_land`` (spec §2)."""
    sea = ops.unary_union([osm_sea, to_sea]).difference(to_land)
    return sea.buffer(0)


def apply_lidar_shoreline(coastline, tile):
    """The vetted OSM ``coastline`` with this build's lidar product applied
    (unchanged when there is none, it is empty, or it is stale)."""
    product = _load_product(tile)
    if product is None or coastline is None or coastline.is_empty:
        return coastline
    if product["to_sea"].is_empty and product["to_land"].is_empty:
        return coastline
    import O4_Vector_Map as VMAP

    osm_sea = VMAP.sea_area_from_coastline(coastline, tile.lat, tile.lon,
                                           False)
    if osm_sea.is_empty:
        return coastline
    return _sea_to_coastline(
        _merged_sea(osm_sea, product["to_sea"], product["to_land"]))


def _product_path(tile):
    build_dir = getattr(tile, "build_dir", None)
    return os.path.join(build_dir, PRODUCT_NAME) if build_dir else None


def _band_key(tile):
    """``(vrt path, key string)`` of the tile's current band, or None."""
    import O4_Elevation_Level as ELEV
    import O4_File_Names as FNAMES

    if not ELEV.is_coastline_mode(getattr(tile, "elevation_level", "auto")):
        return None
    try:
        with open(FNAMES.coastline_band_index(tile.lat, tile.lon),
                  encoding="utf-8") as f:
            vrt_name = json.load(f).get("vrt")
    except (OSError, ValueError):
        return None
    if not vrt_name:
        return None
    vrt = os.path.join(FNAMES.coastline_band_directory(tile.lat, tile.lon),
                       vrt_name)
    if not os.path.isfile(vrt):
        return None
    return vrt, "%s|%d|v%d" % (vrt_name, int(os.path.getmtime(vrt)),
                               PRODUCT_VERSION)


def _load_product(tile):
    memo = getattr(tile, "_lidar_shoreline", "unset")
    if memo != "unset":
        return memo
    product = None
    path = _product_path(tile)
    band = _band_key(tile) if path and os.path.isfile(path) else None
    if band:
        try:
            with open(path, encoding="utf-8") as f:
                stored = json.load(f)
            if stored.get("key") == band[1]:
                product = {name: wkb.loads(bytes.fromhex(stored[name]))
                           for name in ("to_sea", "to_land")}
                product["rings"] = [wkb.loads(bytes.fromhex(ring))
                                    for ring in stored.get("rings", ())]
                product["fills"] = stored.get("fills", [])
                if product["to_sea"].is_empty and \
                        product["to_land"].is_empty and \
                        not product["rings"]:
                    product = None
        except (OSError, ValueError, KeyError):
            product = None
    try:
        tile._lidar_shoreline = product
    except Exception:                                      # pragma: no cover
        pass
    return product


def product_identity(tile):
    """16 hex of this build's product GEOMETRY, ``""`` without one: the
    patch's DEM fingerprint row (a re-derivation giving the same shore
    keeps every patch; a moved shore, or a lidar hole that took the
    survey's height, rebuilds them).  The mesh points of a rock move
    neither the coast nor the raster a patch reads: not a part of it."""
    product = _load_product(tile)
    if product is None or (product["to_sea"].is_empty and
                           product["to_land"].is_empty and
                           not product["fills"]):
        return ""
    digest = hashlib.sha256()
    for name in ("to_sea", "to_land"):
        digest.update(product[name].wkb)
    if product["fills"]:
        digest.update(json.dumps(["bilinear", product["fills"]],
                                 sort_keys=True).encode("utf-8"))
    return digest.hexdigest()[:16]


def fill_rock_holes(tile):
    """The lidar holes over this build's rocks take the coast survey's
    height (spec §6), in the raster the band was just baked into."""
    product = _load_product(tile)
    if product is None or not product["rings"]:
        return 0
    nodes = ROCKS.apply_fills(tile.dem, tile.lat, tile.lon, product["fills"])
    tile._rock_ground = ROCK_MESH.ground_below(tile.dem, product["rings"])
    if not product["fills"]:
        return 0
    UI.vprint(1, "   Coast rocks: %d lidar hole(s) take the coast survey's"
              " height (%d grid nodes)." % (len(product["fills"]), nodes))
    return nodes


def insert_rock_points(vector_map, tile, patches_area=None):
    """This build's drawn rocks keep their heights in the mesh (spec §6)."""
    import O4_File_Names as FNAMES

    path = FNAMES.rock_heights_file(tile)
    product = _load_product(tile)
    if product is None or not product["rings"]:
        ROCK_MESH.write(path, None)
        return 0
    (points, added, spacing, rows) = ROCK_MESH.insert_points(
        vector_map, tile, product["rings"], _held_lidar(tile),
        product["fills"], _survey_cells(tile) if product["fills"] else (),
        taken=patches_area)
    ROCK_MESH.write(path, rows, added)
    UI.vprint(1, "   Coast rocks: %d mesh point(s) inside %d drawn rock(s),"
              " %s." % (points, len(product["rings"]),
                        "the working grid's own" if spacing is None
                        else "%g m apart" % spacing))
    return points


def _held_lidar(tile):
    """``[(path, its west, south, east, north)]`` of every shore-setting
    raster the coastline band's folder holds at :data:`FINE_M` or finer,
    coarsest first, whether or not this build's band uses it."""
    import O4_Airport_Elevation_Insets as INSETS
    import O4_File_Names as FNAMES
    from osgeo import gdal

    found = []
    folder = FNAMES.coastline_band_directory(tile.lat, tile.lon)
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
        path = os.path.join(folder, name)
        if not (name.startswith("cell_") and name.endswith(".tif") and
                _sets_the_shore(path, INSETS.elevation_providers_dict)):
            continue
        try:
            data = gdal.Open(path)
            posting = _posting_m(data)
        except (AttributeError, RuntimeError):
            continue                        # unreadable: the next one answers
        (x0, dx, _r, y0, _s, dy) = data.GetGeoTransform()
        if posting <= FINE_M * 1.05:
            found.append((-posting, path, (x0, y0 + dy * data.RasterYSize,
                                           x0 + dx * data.RasterXSize, y0)))
    return [(path, box) for (_posting, path, box) in sorted(found)]


def _clear_memos(tile):
    """Forget the product and every partition memo read from it."""
    for name in _MEMOS:
        try:
            delattr(tile, name)
        except AttributeError:
            pass


def ensure_lidar_shoreline(tile):
    """Derive and write this build's product (spec §2); never raises."""
    path = _product_path(tile)
    if not path:
        return None
    if os.path.isfile(path):
        os.remove(path)
    _clear_memos(tile)
    band = _band_key(tile)
    if band is None or getattr(tile, "custom_dem", ""):
        return None
    try:
        product = _derive(tile, band[0])
    except Exception as error:                             # pragma: no cover
        UI.vprint(1, "   WARNING: lidar shoreline not derived (",
                  type(error).__name__, error, "); the OSM coastline stands.")
        product = None
    if product is None:
        return None
    to_sea, to_land, rocks = product
    stored = {"key": band[1], "to_sea": to_sea.wkb_hex,
              "to_land": to_land.wkb_hex}
    if rocks["rings"]:
        stored["rings"] = [ring.wkb_hex for ring in rocks["rings"]]
        stored["fills"] = rocks["fills"]
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(stored, f)
    _clear_memos(tile)
    m2 = GEO.lat_to_m * GEO.lon_to_m(tile.lat + 0.5)
    UI.vprint(1, "   Lidar shoreline: %.0f m2 of OSM land is sea, %.0f m2 of"
              " OSM sea is land (inside the <= %g m band)."
              % (to_sea.area * m2, to_land.area * m2, FINE_M))
    if rocks["rings"] or rocks["land"]:
        UI.vprint(1, "   Coast rocks: %d in the sea, %d of them land beyond"
                  " the shoreline's reach, %d hole(s) read from the coast"
                  " survey." % (len(rocks["rings"]), len(rocks["land"]),
                                len(rocks["fills"])))
    return path


def _derive(tile, vrt):
    """``(to_sea, to_land, rocks)`` tile-relative, or None without fine
    cells or a coastline.  ``rocks`` (spec §6): ``rings`` the mesh owes
    points inside, ``land`` the footprints that are land at any reach
    (already in ``to_land``), ``fills`` the survey heights of the holes."""
    import O4_Airport_Elevation_Insets as INSETS
    import O4_Vector_Map as VMAP
    from osgeo import gdal

    coastline, custom = VMAP.cached_coastline_multilinestring(tile)
    if coastline is None or custom:
        return None
    osm_sea = VMAP.sea_area_from_coastline(coastline, tile.lat, tile.lon,
                                           False)
    if osm_sea.is_empty:
        return None
    absolute = lambda g: translate(g, xoff=tile.lon, yoff=tile.lat)  # noqa
    sea_wkt = absolute(osm_sea).wkt
    deg = REACH_M / GEO.lat_to_m
    coast_wkt = absolute(coastline.buffer(deg)).wkt
    cells = [p for p in (gdal.Open(vrt).GetFileList() or [])
             if p.lower().endswith(".tif")]
    sea_parts, land_parts = [], []
    rocks = {"rings": [], "land": [], "fills": []}
    providers = INSETS.elevation_providers_dict
    answers = lambda path: (  # noqa: E731
        _sets_the_shore(path, providers) and _is_fine(path))
    groups = {cell: [fill for fill in fills if answers(fill)]
              for (cell, fills) in sorted(_members_by_cell(cells).items())
              if answers(cell)}
    if not groups:
        return None
    survey = _survey_cells(tile)
    islets = geometry.MultiPolygon([
        geometry.Polygon(ring) for sea in getattr(osm_sea, "geoms", [osm_sea])
        for ring in sea.interiors if geometry.Polygon(ring).area
        * GEO.lat_to_m * GEO.lon_to_m(tile.lat + 0.5) <= ROCKS.SMALL_M2])
    coast = (sea_wkt, coast_wkt, absolute(islets).wkt)
    members = [cell for cell in cells if cell in groups or any(
        cell in fills for fills in groups.values())]
    for (cell, fills) in groups.items():
        found = _rocks_of_cell(cell, members, survey, coast)
        answer = _cell(cell, sea_wkt, coast_wkt, fills, found.pop("mask"))
        sea_parts.append(answer[0])
        land_parts.append(answer[1])
        for name, rows in found.items():
            rocks[name].extend(rows)
    back = lambda g: translate(g, xoff=-tile.lon, yoff=-tile.lat)  # noqa
    rocks["rings"] = [back(ring) for ring in rocks["rings"]]
    return (back(ops.unary_union(sea_parts)),
            back(ops.unary_union(land_parts + rocks["land"])), rocks)


def _survey_cells(tile):
    """The 10 m coast survey's cells on disk, none when it cannot be had:
    the rocks then come from the lidar alone."""
    import O4_Bathymetry_Band as BATHYBAND

    try:
        return BATHYBAND.coast_survey_cells(tile)
    except Exception as error:                             # pragma: no cover
        UI.vprint(1, "   WARNING: the coast survey is unreadable (",
                  type(error).__name__, error, "); lidar holes stay holes.")
        return []


def _is_fine(path):
    """Is the band cell ``path`` at or below :data:`FINE_M`?"""
    from osgeo import gdal

    return _posting_m(gdal.Open(path)) <= FINE_M * 1.05


def _posting_m(data):
    return abs(data.GetGeoTransform()[5]) * GEO.lat_to_m


def _rocks_of_cell(path, members, survey, coast):
    """``{mask, rings, land, fills}`` of one band cell (spec §6): the cells
    of it that are land whatever the reach (``None`` without one), and, in
    absolute degrees, the rocks whose middle lies in it.

    Read at the cell's own decimated posting from every shore-setting
    member of the band (lowest first) with a margin the widest small rock
    fits in, so a rock on a cell edge is one rock.  ``coast``: the WKT of
    OSM's sea, of the reach around its coastline and of its islets."""
    import O4_Elevation_Level as ELEV
    import O4_Layer_Shore_Fill as SHORE_FILL
    from osgeo import gdal

    data = gdal.Open(path)
    x0, dx, _, y0, _, dy = data.GetGeoTransform()
    k = max(1, int(round(POSTING_M / _posting_m(data))))
    cols, rows = data.RasterXSize // k, data.RasterYSize // k
    sx, sy = dx * data.RasterXSize / cols, abs(dy) * data.RasterYSize / rows
    step_m = (sy * GEO.lat_to_m, sx * GEO.lon_to_m(y0 - 0.5 * rows * sy))
    margin = int(math.ceil(2.0 * math.sqrt(ROCKS.SMALL_M2 / math.pi)
                           / min(step_m)))
    x0, y0 = x0 - margin * sx, y0 + margin * sy
    shape = (rows + 2 * margin, cols + 2 * margin)
    grid_x = x0 + sx * (numpy.arange(shape[1]) + 0.5)
    grid_y = y0 - sy * (numpy.arange(shape[0]) + 0.5)
    sea, zone, islets = (
        ELEV._region_strip_mask(wkt, grid_x, grid_y, 0, shape[0], sx, sy)
        for wkt in coast)
    out = {"mask": None, "rings": [], "land": [], "fills": []}
    shore = sea | zone
    if not shore.any():
        return out
    # a rock has sea or the reach all around it: only their window is read
    crop = tuple(slice(int(hit[0]), int(hit[-1]) + 1) for hit in (
        numpy.flatnonzero(shore.any(axis=axis)) for axis in (1, 0)))
    sea, zone, islets = sea[crop], zone[crop], islets[crop]
    (top, left) = (crop[0].start, crop[1].start)
    transform = (x0 + left * sx, sx, 0.0, y0 - top * sy, 0.0, -sy)
    mosaic = gdal.BuildVRT("", members, options=gdal.BuildVRTOptions(
        resolution="user", xRes=sx, yRes=sy, resampleAlg="nearest",
        outputBounds=(transform[0], transform[3] - sea.shape[0] * sy,
                      transform[0] + sea.shape[1] * sx, transform[3]),
        srcNodata=-32768, VRTNodata=-32768))
    values = mosaic.GetRasterBand(1).ReadAsArray(
        0, 0, sea.shape[1], sea.shape[0])
    valid = numpy.isfinite(values) & (values != -32768)
    heights = ROCKS.survey_heights(survey, transform, sea.shape)
    extent = SHORE_FILL.footprint_mask(
        [SHORE_FILL.raster_members(member)[0][0] for member in members],
        grid_x[crop[1]], grid_y[crop[0]])
    mask = numpy.zeros(shape, dtype=bool)
    for rock in ROCKS.find_rocks(values, valid, extent, heights, sea, zone,
                                 islets, step_m):
        window = rock["window"]
        mask[crop][window] |= rock["land"]
        middle = [0.5 * (s.start + s.stop) + edge.start
                  for (s, edge) in zip(window, crop, strict=True)]
        if not (margin <= middle[0] < margin + rows
                and margin <= middle[1] < margin + cols):
            continue                       # the neighbour cell's rock
        if rock["small"]:
            out["rings"].append(_outline(rock["body"], window, transform))
        if rock["land"].any():
            out["land"].append(_outline(rock["land"], window, transform))
        if rock["hole"].any():
            out["fills"].append(ROCKS.packed_fill(
                heights, rock["hole"], window, transform))
    mask = mask[margin:margin + rows, margin:margin + cols]
    if mask.any():
        out["mask"] = mask
    return out


def _members_by_cell(paths):
    """``{uppermost raster: [the fills under it, upper first]}`` of the
    band's members ``paths``, lowest first (#2351: a cell its first source
    covers in part).  A cell's shore is its uppermost
    source's; the fills answer only that one's voids (:func:`_cell`)."""
    by_cell = {}
    for path in paths:
        by_cell.setdefault(os.path.basename(path)[:10], []).append(path)
    return {members[-1]: members[-2::-1] for members in by_cell.values()}


def _sets_the_shore(path, providers):
    """Does the band cell ``path`` come from a provider whose heights are
    the GROUND, so that its sea edge is the shore?  Not from a SURFACE
    model (either of the definition's two declarations of one): its
    blunders over water read as land.  The provider is the one whose code
    leads the cell's name after ``cell_CC_RR_``
    (``O4_File_Names._graded_cell_stem``; the longest match).  A cell no
    known provider claims is not evidence: OSM stands."""
    import O4_Airport_Elevation_Insets as INSETS

    stem = os.path.basename(path).split("_", 3)[-1].lower()
    codes = [code for code in providers
             if stem.startswith(code.lower() + "_")]
    if not codes:
        return False
    definition = providers[max(codes, key=len)]
    return not (definition.get(INSETS.SURFACE_MODEL_BUILDING_MASKING)
                or definition.get(INSETS.STEREO_SURFACE_MODEL))


def _cell(path, sea_wkt, coast_wkt, fills=(), rocks=None):
    """One fine band cell's ``(to_sea, to_land)`` in absolute degrees.  Its
    voids read ``fills``; ``rocks``: :func:`_rocks_of_cell`'s mask."""
    import O4_Elevation_Level as ELEV
    from osgeo import gdal

    data = gdal.Open(path)
    x0, dx, _, y0, _, dy = data.GetGeoTransform()
    res_m = _posting_m(data)
    k = max(1, int(round(POSTING_M / res_m)))
    cols, rows = data.RasterXSize // k, data.RasterYSize // k
    band = data.GetRasterBand(1)
    values = band.ReadAsArray(buf_xsize=cols, buf_ysize=rows)
    nodata = band.GetNoDataValue()
    valid = numpy.isfinite(values)
    if nodata is not None:
        valid &= values != nodata
    for name in fills:
        under = gdal.Open(name)
        under_band = under.GetRasterBand(1)
        more = under_band.ReadAsArray(buf_xsize=cols, buf_ysize=rows)
        take = ~valid & numpy.isfinite(more) & (
            more != under_band.GetNoDataValue())
        values[take] = more[take]
        valid |= take
    sx, sy = dx * data.RasterXSize / cols, abs(dy) * data.RasterYSize / rows
    grid_x = x0 + sx * (numpy.arange(cols) + 0.5)
    grid_y = y0 - sy * (numpy.arange(rows) + 0.5)

    def mask(wkt):
        return ELEV._region_strip_mask(wkt, grid_x, grid_y, 0, rows, sx, sy)

    to_sea, to_land = _classify(values, valid, mask(sea_wkt), mask(coast_wkt),
                               res_m * k, rocks)
    transform = (x0, sx, 0.0, y0, 0.0, -sy)
    m2_per_deg2 = GEO.lat_to_m * GEO.lon_to_m(y0)
    return tuple(_polygons(grid, transform, m2_per_deg2, k * res_m)
                 for grid in (to_sea, to_land))


def _polygons(grid, transform, m2_per_deg2, posting_m):
    """The True cells of ``grid`` as simplified polygons (spec §3.5)."""
    if not grid.any():
        return geometry.MultiPolygon()
    # The polygons are the cells' own edges: a staircase of posting-sized
    # steps (owner 2026-11-29, LESO at 5 m: "blocky water line").  Round
    # the steps off (open then close at half a posting) and simplify at a
    # full posting, so a diagonal shore is a line, not stairs.
    step = max(SIMPLIFY_M, posting_m) / GEO.lat_to_m
    half = 0.5 * step
    floor = 4.0 * posting_m * posting_m / m2_per_deg2
    union = (_cells_union(grid, transform)
             .buffer(-half, quad_segs=2).buffer(2 * half, quad_segs=2)
             .buffer(-half, quad_segs=2).simplify(step))
    kept = [p for p in getattr(union, "geoms", [union])
            if p.geom_type == "Polygon" and p.area >= floor]
    return geometry.MultiPolygon(kept)


def _outline(body, window, transform):
    """A rock's cells as one geometry, its staircase rounded off.  Closed
    first, where :func:`_polygons` opens first: the smallest rock is a few
    cells, which that would drop."""
    (x0, dx, _r, y0, _s, dy) = transform
    half = 0.5 * abs(dy)
    return (_cells_union(body, (x0 + window[1].start * dx, dx, 0.0,
                                y0 + window[0].start * dy, 0.0, dy))
            .buffer(half, quad_segs=2).buffer(-2 * half, quad_segs=2)
            .buffer(half, quad_segs=2).simplify(half).buffer(0))


def _cells_union(grid, transform):
    """The True cells of ``grid`` as one geometry, edge for edge."""
    from elevation_access.gdal_support import memory_vector_driver
    from osgeo import gdal, ogr

    raster = gdal.GetDriverByName("MEM").Create(
        "", grid.shape[1], grid.shape[0], 1, gdal.GDT_Byte)
    raster.SetGeoTransform(transform)
    raster.GetRasterBand(1).WriteArray(grid.astype(numpy.uint8))
    source = memory_vector_driver().CreateDataSource("shore")
    layer = source.CreateLayer("shore", None, ogr.wkbPolygon)
    band = raster.GetRasterBand(1)
    gdal.Polygonize(band, band, layer, -1, [])
    parts = [wkb.loads(bytes(feature.GetGeometryRef().ExportToWkb()))
             for feature in layer]
    source = raster = None
    return ops.unary_union(parts)
