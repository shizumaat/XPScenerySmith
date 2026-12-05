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
  keeps its height: the mesh is given points inside its ring
  (``O4_Rock_Mesh``), because every ring corner shared with the sea is
  levelled to 0 and the mesher, short of its point budget, spends it on
  bigger triangles first.

Pure arrays and shapely; GDAL only in :func:`survey_heights`.
"""

from __future__ import annotations

import base64
import zlib

import numpy
from scipy import ndimage

TOP_M = 4.0              # the approved rule, RULINGS 2026-12-01a (1)
FOOT_M = 2.5
MIN_M2 = 100.0
STEEP = 0.5
STEEP_PERCENTILE = 90.0
#: A SMALL rock (the approved study's islet): the ones holes are filled on
#: and mesh points are given to; a bigger island is ordinary ground.
SMALL_M2 = 3.0e5

_VOID = -32768.0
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


def sample(row, x, y):
    """A packed row's height at absolute degrees ``x``, ``y`` (arrays):
    bilinear between its cell centres, over those that have one; NaN where
    the cell the point lies in has none."""
    from O4_Elevation_Level import _renormalized_bilinear

    (rows, cols) = row["shape"]
    heights = numpy.frombuffer(
        zlib.decompress(base64.b64decode(row["heights"])),
        dtype="<f4").reshape(rows, cols)
    known = numpy.isfinite(heights)
    heights = numpy.where(known, heights, _VOID)
    at = lambda r, c: heights[numpy.clip(r, 0, rows - 1),  # noqa: E731
                              numpy.clip(c, 0, cols - 1)]
    right = (numpy.asarray(x) - row["west"]) / row["dx"] - 0.5
    down = (row["north"] - numpy.asarray(y)) / row["dy"] - 0.5
    (r, c) = (numpy.floor(down).astype(int), numpy.floor(right).astype(int))
    (values, _) = _renormalized_bilinear(
        (at(r, c), at(r, c + 1), at(r + 1, c), at(r + 1, c + 1)),
        right - c, down - r, _VOID)
    (r, c) = (numpy.floor(down + 0.5).astype(int),
              numpy.floor(right + 0.5).astype(int))
    own = (r >= 0) & (r < rows) & (c >= 0) & (c < cols)
    own[own] = known[r[own], c[own]]
    return numpy.where(own, values, numpy.nan)


def nodes_between(dem, box):
    """``(rows, cols)`` slices of the working grid's nodes in the
    tile-relative ``(west, south, east, north)``, clipped to the grid."""
    x_step = (dem.x1 - dem.x0) / (dem.nxdem - 1)
    y_step = (dem.y1 - dem.y0) / (dem.nydem - 1)
    (west, south, east, north) = box
    return (slice(max(int(numpy.ceil((dem.y1 - north) / y_step)), 0),
                  min(int((dem.y1 - south) / y_step) + 1, dem.nydem)),
            slice(max(int(numpy.ceil((west - dem.x0) / x_step)), 0),
                  min(int((east - dem.x0) / x_step) + 1, dem.nxdem)))


def apply_fills(dem, lat, lon, fills):
    """Write every fill row's heights into ``dem.alt_dem`` at the working
    nodes inside its hole, bilinear; returns how many nodes."""
    x_step = (dem.x1 - dem.x0) / (dem.nxdem - 1)
    y_step = (dem.y1 - dem.y0) / (dem.nydem - 1)
    written = 0
    for fill in fills:
        (west, north) = (fill["west"] - lon, fill["north"] - lat)
        (rows, cols) = nodes_between(dem, (
            west, north - fill["shape"][0] * fill["dy"],
            west + fill["shape"][1] * fill["dx"], north))
        (x, y) = numpy.meshgrid(
            dem.x0 + x_step * numpy.arange(cols.start, cols.stop) + lon,
            dem.y1 - y_step * numpy.arange(rows.start, rows.stop) + lat)
        values = sample(fill, x, y)
        window = dem.alt_dem[rows, cols]
        hit = numpy.isfinite(values)
        window[hit] = values[hit]
        written += int(hit.sum())
    return written
