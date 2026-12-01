"""THE COAST'S ROCKS (#2351, RULINGS 2026-12-01a, spec
``docs/specs/lidar-shoreline-spec.md`` section 6).

A ROCK is a separate body in the sea: ground above :data:`FOOT_M` on at
least :data:`MIN_M2`, its top at :data:`TOP_M` or more, steep (the
:data:`STEEP_PERCENTILE` th percentile of its slope at :data:`STEEP` or
more).  Low-tide sand and surf are not steep and stay sea beyond the
shoreline's reach.  Three things follow from it, and nothing follows on a
coast without one:

* a rock wholly in the mapped sea is LAND at any offshore distance;
* a HOLE in the lidar that is a rock by itself in the 10 m coast survey
  (the bathymetry band already on disk; never a surface model) is land
  and takes the survey's height (:func:`apply_fills`);
* a small rock that is drawn, or a mapped islet as high and as wide,
  keeps its height: the mesh is given the
  working grid's own nodes inside its ring (:func:`insert_mesh_points`),
  because every ring corner shared with the sea is levelled to 0 and the
  mesher, short of its point budget, spends it on bigger triangles first.

Pure arrays and shapely; GDAL only in :func:`survey_heights`.
"""

from __future__ import annotations

import base64
import zlib

import numpy
import O4_Geo_Utils as GEO
from scipy import ndimage

TOP_M = 4.0              # the approved rule, RULINGS 2026-12-01a (1)
FOOT_M = 2.5
MIN_M2 = 100.0
STEEP = 0.5
STEEP_PERCENTILE = 90.0
#: A SMALL rock (the approved study's islet): the ones holes are filled on
#: and mesh points are given to; a bigger island is ordinary ground.
SMALL_M2 = 3.0e5

_EIGHT = numpy.ones((3, 3), dtype=bool)


def _steepness(heights, body, step_m):
    """The :data:`STEEP_PERCENTILE` th percentile slope of ``body`` (window
    arrays, at least one cell of margin); ``step_m`` is ``(row, column)``."""
    (rows, cols) = numpy.gradient(heights, *step_m)
    return float(numpy.percentile(numpy.hypot(rows, cols)[body],
                                  STEEP_PERCENTILE))


def _bodies(heights, ground, step_m):
    """``[(window, body, steep)]`` of every body of ``heights`` (metres, 0
    where unknown) as wide and as high as a rock among the cells ``ground``
    admits, apart from those that touch the array's edge (they go on
    beyond it)."""
    labels, count = ndimage.label(ground & (heights > FOOT_M), _EIGHT)
    if not count:
        return []
    cell_m2 = step_m[0] * step_m[1]
    sizes = numpy.bincount(labels.ravel(), minlength=count + 1) * cell_m2
    tall = numpy.bincount(labels[heights >= TOP_M], minlength=count + 1)
    keep = (sizes >= MIN_M2) & (tall > 0)
    for edge in (labels[0], labels[-1], labels[:, 0], labels[:, -1]):
        keep[edge] = False
    keep[0] = False
    found = []
    boxes = ndimage.find_objects(labels)
    for index in numpy.flatnonzero(keep):
        window = tuple(slice(max(s.start - 1, 0), s.stop + 1)
                       for s in boxes[index - 1])
        body = labels[window] == index
        found.append((window, body, _steepness(
            heights[window], body, step_m) >= STEEP))
    return found


def _holes(valid, survey, extent, shore, step_m):
    """The cells the lidar has no answer for and the coast survey knows as
    a rock: one that is separate, small, steep and at sea in the SURVEY
    (a cliff it draws some metres seaward of the lidar's is not), whose
    part in the void is wide, high and steep enough by itself."""
    holes = numpy.zeros_like(valid)
    heights = numpy.where(survey > 0.0, survey, 0.0)
    for window, body, steep in _bodies(heights, extent, step_m):
        void = body & ~valid[window]
        if not (steep and _is_small(body, window, extent, shore, step_m)
                and void.any()):
            continue
        for inner, part, rock in _bodies(
                numpy.where(body, heights[window], 0.0), void, step_m):
            holes[window][inner] |= part & rock
    return holes


def _is_small(body, window, extent, shore, step_m):
    """A body of :data:`SMALL_M2` at most, all around it sea or the
    shoreline's reach, and ground the cells cover."""
    around = ndimage.binary_dilation(body, _EIGHT) & ~body
    return (body.sum() * step_m[0] * step_m[1] <= SMALL_M2
            and not (around & ~(shore & extent)[window]).any())


def find_rocks(values, valid, extent, survey, sea, shore_zone, islets,
               step_m):
    """The rocks of one lidar grid: ``[{window, body, land, hole, small}]``.

    ``values``/``valid``: the lidar; ``extent``: the ground its cells
    cover (a hole is a hole IN it, and a body cut by its edge is not
    known to be separate); ``survey``: the coast survey on the same grid
    (NaN where it has no answer; ``None`` without one); ``sea``: OSM's
    sea; ``shore_zone``: the shoreline's reach around its coastline;
    ``islets``: its small islands; ``step_m``: ``(row, column)`` spacing
    in metres.  ``land`` marks the cells that are land whatever the reach,
    ``hole`` those that take the survey's height, both inside ``window``;
    ``body`` is the rock's footprint, and ``small`` says the mesh owes it
    points.
    """
    heights = numpy.where(valid, values, 0.0).astype(numpy.float32)
    numpy.maximum(heights, 0.0, out=heights)
    shore = sea | shore_zone
    holes = numpy.zeros_like(valid)
    if survey is not None:
        holes = _holes(valid, survey, extent, shore, step_m)
        heights[holes] = survey[holes]
    rocks = []
    for window, body, steep in _bodies(heights, valid | holes, step_m):
        if not steep and not (body & islets[window]).any():
            continue
        small = _is_small(body, window, extent, shore, step_m)
        in_sea = steep and not (body & ~sea[window]).any() and extent[
            window][ndimage.binary_dilation(body, _EIGHT)].all()
        if not (in_sea or small):
            continue
        hole = body & holes[window] & small
        rocks.append({"window": window, "body": body, "hole": hole,
                      "land": body.copy() if in_sea else hole.copy(),
                      "small": small})
    return rocks


def survey_heights(paths, geotransform, shape):
    """The coast-survey cells ``paths`` on one grid (EPSG:4326, bilinear),
    NaN where none of them answers; ``None`` when they cannot be read."""
    from osgeo import gdal

    if not paths:
        return None
    (x0, dx, _r, y0, _s, dy) = geotransform
    (rows, cols) = shape
    try:
        warped = gdal.Warp("", list(paths), options=gdal.WarpOptions(
            format="MEM", outputType=gdal.GDT_Float32, dstSRS="EPSG:4326",
            outputBounds=(x0, y0 + rows * dy, x0 + cols * dx, y0),
            width=cols, height=rows, resampleAlg="bilinear",
            srcNodata=-32768.0, dstNodata=-32768.0))
        values = warped.GetRasterBand(1).ReadAsArray()
    except RuntimeError:
        return None
    return numpy.where(values == -32768.0, numpy.nan, values)


def packed_fill(heights, hole, window, geotransform):
    """One hole's survey heights as a JSON row (NaN outside the hole)."""
    (x0, dx, _r, y0, _s, dy) = geotransform
    values = numpy.where(hole, heights[window], numpy.nan).astype("<f4")
    return {"west": x0 + window[1].start * dx,
            "north": y0 + window[0].start * dy, "dx": dx, "dy": -dy,
            "shape": list(values.shape),
            "heights": base64.b64encode(
                zlib.compress(values.tobytes(), 9)).decode("ascii")}


def apply_fills(dem, lat, lon, fills):
    """Write every fill row's heights into ``dem.alt_dem`` at the working
    nodes inside its hole; returns how many nodes."""
    x_step = (dem.x1 - dem.x0) / (dem.nxdem - 1)
    y_step = (dem.y1 - dem.y0) / (dem.nydem - 1)
    written = 0
    for fill in fills:
        (rows, cols) = fill["shape"]
        heights = numpy.frombuffer(
            zlib.decompress(base64.b64decode(fill["heights"])),
            dtype="<f4").reshape(rows, cols)
        west = (fill["west"] - lon - dem.x0) / x_step
        north = (dem.y1 - (fill["north"] - lat)) / y_step
        c0 = max(int(numpy.ceil(west)), 0)
        c1 = min(int(west + cols * fill["dx"] / x_step), dem.nxdem - 1)
        r0 = max(int(numpy.ceil(north)), 0)
        r1 = min(int(north + rows * fill["dy"] / y_step), dem.nydem - 1)
        if c0 > c1 or r0 > r1:
            continue
        col = ((numpy.arange(c0, c1 + 1) - west) * x_step / fill["dx"])
        row = ((numpy.arange(r0, r1 + 1) - north) * y_step / fill["dy"])
        values = heights[numpy.ix_(
            numpy.clip(row.astype(int), 0, rows - 1),
            numpy.clip(col.astype(int), 0, cols - 1))]
        window = dem.alt_dem[r0:r1 + 1, c0:c1 + 1]
        hit = numpy.isfinite(values)
        window[hit] = values[hit]
        written += int(hit.sum())
    return written


def _ring_nodes(dem, ring):
    """The working grid's own nodes inside ``ring`` (tile-relative
    degrees), ``(n, 2)``, rounded like every node of the vector map."""
    import shapely

    x_step = (dem.x1 - dem.x0) / (dem.nxdem - 1)
    y_step = (dem.y1 - dem.y0) / (dem.nydem - 1)
    (west, south, east, north) = ring.bounds
    cols = numpy.arange(int(numpy.ceil((west - dem.x0) / x_step)),
                        int((east - dem.x0) / x_step) + 1)
    rows = numpy.arange(int(numpy.ceil((dem.y1 - north) / y_step)),
                        int((dem.y1 - south) / y_step) + 1)
    (x, y) = numpy.meshgrid(dem.x0 + cols * x_step, dem.y1 - rows * y_step)
    (x, y) = (x.ravel(), y.ravel())
    inside = shapely.contains_xy(ring, x, y)
    return numpy.round(numpy.column_stack((x[inside], y[inside])), 9)


def insert_mesh_points(vector_map, tile, rings, taken=None):
    """Give the mesh the working grid's nodes inside every drawn rock's
    ring, as free nodes of the vector map; returns how many.

    Half a posting clear of every constrained edge, so no triangle is
    thinner than the grid already allows, and never inside ``taken`` (the
    patch coverage, whose faces keep their own heights)."""
    import shapely

    found = [nodes for nodes in (_ring_nodes(tile.dem, part) for ring in rings
                                 for part in getattr(ring, "geoms", [ring]))
             if len(nodes)]
    if not found:
        return 0
    points = numpy.unique(numpy.concatenate(found), axis=0)
    points = points[(points > 0.0).all(axis=1) & (points < 1.0).all(axis=1)]
    if taken is not None and not taken.is_empty:
        points = points[~shapely.contains_xy(taken, points[:, 0],
                                             points[:, 1])]
    metres = numpy.array([GEO.lon_to_m(tile.lat + 0.5), GEO.lat_to_m])
    clear = 0.5 * min(
        metres[0] * (tile.dem.x1 - tile.dem.x0) / (tile.dem.nxdem - 1),
        metres[1] * (tile.dem.y1 - tile.dem.y0) / (tile.dem.nydem - 1))
    nodes = vector_map.nodes_dico
    ends = numpy.array([(nodes[a], nodes[b])
                        for (a, b) in vector_map.dico_edges], dtype=float)
    if len(ends) and len(points):
        tree = shapely.STRtree(shapely.linestrings(ends * metres))
        near = tree.query(shapely.points(points * metres),
                          predicate="dwithin", distance=clear)[0]
        points = numpy.delete(points, numpy.unique(near), axis=0)
    if not len(points):
        return 0
    for (x, y), z in zip(points.tolist(), tile.dem.alt_vec(points),
                           strict=True):
        vector_map.insert_node(x, y, float(z))
    return len(points)
