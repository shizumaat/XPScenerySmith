"""THE COAST'S ROCKS IN THE MESH (#2351 E, #2358;
``docs/specs/lidar-shoreline-spec.md`` sections 6.3 and 7).

Inside the ring of every drawn small rock the mesh is given free points,
and their heights are the rock's own:

* a point lattice of 2 m, of 3 m when 2 m is more than the rocks may take
  of the triangle cap (:func:`_affordable`), the working grid's own nodes
  and heights otherwise;
* heights read bilinear from the finest lidar HELD for the place (nothing
  is downloaded for it, a surface model never answers), and where that has
  a hole that is the rock's, from the coast survey's fill;
* kept beside the ``.poly`` (:func:`write`) and given to every
  vertex inside the ring, the mesher's own included, before the mesh step
  does anything else with its vertices (:func:`apply_heights`): the sea,
  the patches, the cuts and the road banks speak after it.

The ``.alt`` is not written: no ground outside the rings moves.  Ground a
later authority wrote into the raster (airport insets and smoothing,
terrain cuts) keeps that one's height (:func:`ground_below`).
"""

from __future__ import annotations

import json
import os

import numpy
import O4_Coast_Rocks as ROCKS
import O4_Geo_Utils as GEO
import O4_UI_Utils as UI

#: The lattices, finest first, and the share of the mesh's vertex budget
#: the rocks may add (#2358's study, section 3: 2 m = 1.6 % on its tile).
SPACINGS_M = (2.0, 3.0)
SHARE = 0.016


def ground_below(dem, rings):
    """The raster's nodes around every ring, as they are now: the ground
    before the airports' insets and the terrain cuts are written."""
    windows = [_window(dem, ring) for ring in rings]
    return [(window, dem.alt_dem[window].copy()) for window in windows]


def _window(dem, ring):
    margin = 2.0 * (dem.x1 - dem.x0) / (dem.nxdem - 1)
    (west, south, east, north) = ring.bounds
    return ROCKS.nodes_between(dem, (west - margin, south - margin,
                                     east + margin, north + margin))


def _moved_ground(dem, ground):
    """Of :func:`ground_below`, the windows where the raster is another
    one's now, as ``(window, which nodes)``."""
    moved = [(window, dem.alt_dem[window] != before)
             for (window, before) in ground]
    return [(window, nodes) for (window, nodes) in moved if nodes.any()]


def _on_moved_ground(dem, ground, x, y):
    """Which tile-relative points read a node of :func:`_moved_ground`."""
    later = numpy.zeros(x.shape, dtype=bool)
    col = (x - dem.x0) / (dem.x1 - dem.x0) * (dem.nxdem - 1)
    row = (dem.y1 - y) / (dem.y1 - dem.y0) * (dem.nydem - 1)
    for (window, moved) in ground:
        for (down, right) in ((0, 0), (0, 1), (1, 0), (1, 1)):
            r = numpy.floor(row).astype(int) + down - window[0].start
            c = numpy.floor(col).astype(int) + right - window[1].start
            here = ((r >= 0) & (r < moved.shape[0])
                    & (c >= 0) & (c < moved.shape[1]))
            later[here] |= moved[r[here], c[here]]
    return later


def _lattice(tile, ring, step):
    """``(first column, first row, columns, rows)`` of the tile's point
    lattice ``step`` (degrees) over ``ring`` and one point around it."""
    (west, south, east, north) = ring.bounds
    first = (int(numpy.floor(west / step[0])), int(numpy.floor(south / step[1])))
    last = (int(numpy.ceil(east / step[0])), int(numpy.ceil(north / step[1])))
    return (*first, last[0] - first[0] + 1, last[1] - first[1] + 1)


def _step_degrees(tile, spacing):
    return (spacing / GEO.lon_to_m(tile.lat + 0.5), spacing / GEO.lat_to_m)


def _lidar_heights(paths, west, north, step, shape):
    """The held lidar ``paths`` (coarsest first) at the ``shape`` points
    from ``(west, north)`` south-east, bilinear between its postings and
    never averaged over more; NaN where none answers."""
    values = numpy.full(shape, numpy.nan)
    if not paths:                              # nothing to warp: GDAL is not needed
        return values
    from osgeo import gdal

    for path in paths:
        try:
            warped = gdal.Warp("", path, options=gdal.WarpOptions(
                format="MEM", outputType=gdal.GDT_Float32,
                outputBounds=(west - 0.5 * step[0],
                              north - (shape[0] - 0.5) * step[1],
                              west + (shape[1] - 0.5) * step[0],
                              north + 0.5 * step[1]),
                width=shape[1], height=shape[0], resampleAlg="bilinear",
                srcNodata=-32768.0, dstNodata=-32768.0,
                warpOptions=["XSCALE=1", "YSCALE=1"]))
            read = warped.GetRasterBand(1).ReadAsArray()
        except (AttributeError, RuntimeError):
            continue                        # unreadable: the next one answers
        answers = numpy.isfinite(read) & (read != -32768.0)
        values[answers] = read[answers]
    return values


def _meet(box, other):
    """Do two ``(west, south, east, north)`` overlap?"""
    return (box[0] < other[2] and other[0] < box[2]
            and box[1] < other[3] and other[1] < box[3])


def _ring_row(tile, ring, spacing, lidar, fills, survey, ground):
    """One ring's heights on the ``spacing`` lattice, as a JSON row
    (``O4_Coast_Rocks.sample``): the ``lidar``'s (``[(path, box)]``), and
    in a hole of ``fills`` the coast ``survey``'s own."""
    step = _step_degrees(tile, spacing)
    (col, row, cols, rows) = _lattice(tile, ring, step)
    x = step[0] * (col + numpy.arange(cols))
    y = step[1] * (row + rows - 1 - numpy.arange(rows))
    (west, east) = (x[0] + tile.lon, x[-1] + tile.lon)
    (south, north) = (y[-1] + tile.lat, y[0] + tile.lat)
    here = (west, south, east, north)
    heights = _lidar_heights(
        [path for (path, box) in lidar if _meet(box, here)],
        west, north, step, (rows, cols))
    (x, y) = numpy.meshgrid(x, y)
    transform = (west - 0.5 * step[0], step[0], 0.0,
                 north + 0.5 * step[1], 0.0, -step[1])
    for fill in fills:
        (down, right) = fill["shape"]
        if not _meet(here, (fill["west"], fill["north"] - down * fill["dy"],
                            fill["west"] + right * fill["dx"],
                            fill["north"])):
            continue
        filled = ROCKS.sample(fill, x + tile.lon, y + tile.lat)
        hole = numpy.isfinite(filled) & ~numpy.isfinite(heights)
        if not hole.any():
            continue
        own = ROCKS.survey_heights(survey, transform, heights.shape)
        if own is not None:
            filled = numpy.where(numpy.isfinite(own), own, filled)
        heights[hole] = filled[hole]
    heights[_on_moved_ground(tile.dem, ground, x, y)] = numpy.nan
    return dict(ROCKS.packed_fill(
        heights, numpy.isfinite(heights), (slice(0, rows), slice(0, cols)),
        transform), ring=ring.wkb_hex)


def _ring_points(tile, ring, spacing):
    """The lattice's points inside ``ring`` (tile-relative degrees), or the
    working grid's own nodes without a ``spacing``; ``(n, 2)``, rounded
    like every node of the vector map."""
    import shapely

    if spacing is None:
        dem = tile.dem
        step = ((dem.x1 - dem.x0) / (dem.nxdem - 1),
                (dem.y1 - dem.y0) / (dem.nydem - 1))
        (rows, cols) = ROCKS.nodes_between(dem, ring.bounds)
        x = dem.x0 + step[0] * numpy.arange(cols.start, cols.stop)
        y = dem.y1 - step[1] * numpy.arange(rows.start, rows.stop)
    else:
        step = _step_degrees(tile, spacing)
        (col, row, cols, rows) = _lattice(tile, ring, step)
        x = step[0] * (col + numpy.arange(cols))
        y = step[1] * (row + numpy.arange(rows))
    (x, y) = (axis.ravel() for axis in numpy.meshgrid(x, y))
    inside = shapely.contains_xy(ring, x, y)
    return numpy.round(numpy.column_stack((x[inside], y[inside])), 9)


def _free_points(tile, rings, spacing, taken, edges, metres):
    """Every ring's points, clear of every constrained edge by half a
    posting of the working grid, a quarter of a finer lattice's (a small
    rock keeps its top just inside the shore's zero; no triangle is
    thinner than that), and never inside ``taken`` (the patch coverage,
    whose faces keep their own heights)."""
    import shapely

    found = [nodes for nodes in (_ring_points(tile, ring, spacing)
                                 for ring in rings) if len(nodes)]
    if not found:
        return numpy.empty((0, 2))
    points = numpy.unique(numpy.concatenate(found), axis=0)
    points = points[(points > 0.0).all(axis=1) & (points < 1.0).all(axis=1)]
    if taken is not None and not taken.is_empty:
        points = points[~shapely.contains_xy(taken, points[:, 0],
                                             points[:, 1])]
    if not (edges and len(points)):
        return points
    dem = tile.dem
    clear = 0.25 * spacing if spacing else 0.5 * min(
        metres[0] * (dem.x1 - dem.x0) / (dem.nxdem - 1),
        metres[1] * (dem.y1 - dem.y0) / (dem.nydem - 1))
    near = edges.query(shapely.points(points * metres),
                       predicate="dwithin", distance=clear)[0]
    return numpy.delete(points, numpy.unique(near), axis=0)


def vertex_budget(limit_tris):
    """``(vertices, floor)`` of a mesh under the ``limit_tris`` setting
    (millions of triangles, 5 when unreadable or out of range): what its
    triangles allow in all, and the least the mesher may add itself."""
    try:
        triangles = float(limit_tris) * 1e6
    except (TypeError, ValueError):
        triangles = 5e6
    if triangles <= 0 or triangles >= 5e7:
        triangles = 5e6
    return triangles / 1.9, 5e5


def _affordable(points, grid_points, nodes, limit_tris):
    """May the rocks have ``points``?  What they add to the working grid's
    own is within their :data:`SHARE` of the mesh's vertices, and the
    mesher keeps its floor for everything else, the airports first."""
    (vertices, floor) = vertex_budget(limit_tris)
    return (points - grid_points <= SHARE * vertices
            and nodes + points + floor <= vertices)


def insert_points(vector_map, tile, rings, lidar=(), fills=(), survey=(),
                  taken=None):
    """Give the mesh free nodes inside every drawn rock's ring; returns
    ``(how many, how many more than the working grid's own nodes, their
    spacing in metres or None for the grid's, the rings' height rows)``."""
    import shapely

    rings = [part for ring in rings for part in getattr(ring, "geoms", [ring])]
    metres = numpy.array([GEO.lon_to_m(tile.lat + 0.5), GEO.lat_to_m])
    nodes = vector_map.nodes_dico
    ends = numpy.array([(nodes[a], nodes[b])
                        for (a, b) in vector_map.dico_edges], dtype=float)
    edges = (shapely.STRtree(shapely.linestrings(ends * metres))
             if len(ends) else None)
    grid = _free_points(tile, rings, None, taken, edges, metres)
    (points, spacing) = (grid, None)
    area = sum(ring.area for ring in rings) * metres.prod()
    room = (len(grid), len(nodes), getattr(tile, "limit_tris", None))
    for candidate in SPACINGS_M:
        if not _affordable(0.5 * area / candidate ** 2, *room):
            continue                   # hopeless: not even laid out
        finer = _free_points(tile, rings, candidate, taken, edges, metres)
        if _affordable(len(finer), *room):
            (points, spacing) = (finer, candidate)
            break
    if not len(points):
        return 0, 0, None, []
    heights = tile.dem.alt_vec(points)
    rows = []
    if spacing is not None:
        ground = _moved_ground(tile.dem,
                               getattr(tile, "_rock_ground", None) or ())
        rows = [_ring_row(tile, ring, spacing, lidar, fills, survey, ground)
                for ring in rings]
        for row in rows:
            own = _at(row, tile, points[:, 0], points[:, 1])
            heights = numpy.where(numpy.isfinite(own), own, heights)
    for (x, y), z in zip(points.tolist(), heights, strict=True):
        vector_map.insert_node(x, y, float(z))
    return len(points), len(points) - len(grid), spacing, rows


def _at(row, tile, x, y):
    """A ring's heights at tile-relative points, NaN outside the ring."""
    import shapely

    inside = shapely.contains_xy(shapely.from_wkb(row["ring"]), x, y)
    z = numpy.full(len(x), numpy.nan)
    z[inside] = ROCKS.sample(row, x[inside] + tile.lon, y[inside] + tile.lat)
    return z


def write(path, rows, added=0):
    """Record the rings' height rows and the points ``added`` to the
    working grid's own; ``None`` (a tile that draws no rock) removes a
    stale record instead."""
    if rows is not None:
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump({"added": added, "rows": rows}, f)
    elif os.path.exists(path):
        os.remove(path)


def report(given):
    """Say how many vertices the rocks' own heights were given to."""
    if given:
        UI.vprint(1, "   Coast rocks: %d vertex(es) inside the drawn rocks"
                  " took the rock's own height." % given)


def read(path):
    """:func:`write`'s record, empty without one."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"added": 0, "rows": []}


def apply_heights(path, tile, vertices):
    """Every vertex of the mesh inside a rock's ring takes the rock's own
    height and slope; returns how many.  ``vertices``: the mesh step's flat
    six-per-vertex array (x, y, height, normal x, normal y, carried z)."""
    rows = read(path)["rows"]
    if not rows:
        return 0
    table = vertices.reshape(-1, 6)
    order = numpy.argsort(table[:, 0], kind="stable")
    sorted_x = table[order, 0]
    given = 0
    for row in rows:
        west = row["west"] - tile.lon
        (first, last) = numpy.searchsorted(
            sorted_x, (west, west + row["shape"][1] * row["dx"]))
        near = order[first:last]
        (x, y) = (table[near, 0], table[near, 1])
        z = _at(row, tile, x, y)
        own = numpy.isfinite(z)
        (near, x, y) = (near[own], x[own], y[own])
        table[near, 2] = z[own]
        # the mesher's own formula, over the rock's heights
        (x, y) = (x + tile.lon, y + tile.lat)
        slope = [
            (ROCKS.sample(row, x + dx, y + dy)
             - ROCKS.sample(row, x - dx, y - dy)) / (2.0 * metres)
            for (dx, dy, metres) in (
                (row["dx"], 0.0, row["dx"] * GEO.lon_to_m(tile.lat + 0.5)),
                (0.0, row["dy"], row["dy"] * GEO.lat_to_m))]
        known = numpy.isfinite(slope[0]) & numpy.isfinite(slope[1])
        length = numpy.sqrt(1.0 + slope[0] ** 2 + slope[1] ** 2)
        for (column, part) in ((3, slope[0]), (4, slope[1])):
            table[near[known], column] = (-part / length)[known]
        given += len(near)
    return given
