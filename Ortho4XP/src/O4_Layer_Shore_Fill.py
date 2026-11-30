"""A fine elevation layer fitted to the one shoreline before it is baked.

Spec ``docs/specs/coastline-band-mesh-detail-spec.md`` (#2326, #2317).

A wide-area lidar layer (the coastline band, the tile-wide numeric
overlay) answers NODATA over the sea and in speckle holes on land (no
ground return under forest, water, steep faces).  The strip bake
(``O4_Elevation_Level.bake_overlay_layer_into_alt_dem``) read every
nodata cell as "no coverage" and handed back to the base DEM over its
feather.  Two measured defects followed:

* at the SHORE the hand-back ran inland from the lidar's sea edge, so
  the 60 m strip of sea cliff next to the water was the 90 m base
  (Kilauea Point, +22-160: |.alt - lidar| rms 10.3 m within 10 m of the
  edge, 0.06 m beyond 150 m);
* in SPECKLE holes the bake alternated lidar and base cell by cell, so
  the working raster was spiky and the mesher refined it to its floor
  (Saba, +17-064: 57 % of the island's land valid at 1 m in ~200,000
  holes, 70 % of land cells at Triangle4XP's curvature cap).

THE RULE (one shoreline = the tree's single SEA/LAND partition,
``O4_Vector_Map.sea_area_from_coastline``): inside the layer's own
footprint, a nodata cell within ``reach`` of valid data is COVERED --
on land it takes the normalized average of the valid cells around it
(a smooth fill, widening until it finds data), in the sea it takes sea
level (0 m, what the mesh draws there).  Only beyond ``reach``, and
outside the footprint, does the layer hand back to the base.  Pure numpy
/ scipy; GDAL only in :func:`raster_members`.
"""

from __future__ import annotations

import numpy
from scipy import ndimage

import O4_Geo_Utils as GEO

#: Sea level, the altitude the mesh gives a sea triangle.
SEA_LEVEL_M = 0.0

#: Jacobi sweeps that relax the filled cells toward the harmonic
#: (plane-exact) interpolant of their covered neighbours: the box mean
#: alone is biased by one-sided support (0.5 m on a 0.3 m/cell plane).
RELAX_SWEEPS = 20



def _normalized_fill(values, valid, reach_cells):
    """``(values, filled)``: every invalid cell within ``reach_cells`` of a
    valid one takes the mean of the valid cells in the smallest box
    (radius 1, 2, 4, ... up to ``reach_cells``) that holds any.

    ``values`` at invalid cells is ignored.  ``filled`` marks the cells
    this call gave a value (``valid`` cells are unchanged and unmarked).
    """
    values = numpy.asarray(values, dtype=numpy.float32)
    valid = numpy.asarray(valid, dtype=bool)
    out = numpy.where(valid, values, 0.0).astype(numpy.float32)
    filled = numpy.zeros(valid.shape, dtype=bool)
    todo = ~valid
    if not todo.any() or not valid.any() or reach_cells < 1:
        return out, filled
    weight = valid.astype(numpy.float32)
    mass = out * weight
    radius = 1
    while todo.any():
        size = 2 * radius + 1
        den = ndimage.uniform_filter(weight, size=size, mode="constant")
        num = ndimage.uniform_filter(mass, size=size, mode="constant")
        hit = todo & (den > 1e-6)
        out[hit] = num[hit] / den[hit]
        filled |= hit
        todo &= ~hit
        if radius >= reach_cells:
            break
        radius = min(2 * radius, int(reach_cells))
    return out, filled


def reconcile(values, valid, inside, sea, reach_cells):
    """``(values, covered)`` for one strip of a layer (all arrays alike).

    ``inside``: the layer's own footprint (its source rasters' boxes);
    ``sea``: the OSM sea (``None`` = unknown: every hole counts as land).
    Land holes inside the footprint within ``reach_cells`` of valid data
    are filled (:func:`_normalized_fill`); sea cells inside the footprint
    within twice the reach of valid-or-filled data take
    :data:`SEA_LEVEL_M`.  ``covered`` = valid | filled | sea-levelled.
    """
    valid = numpy.asarray(valid, dtype=bool)
    inside = numpy.asarray(inside, dtype=bool)
    land_hole = inside & ~valid
    if sea is not None:
        sea = numpy.asarray(sea, dtype=bool)
        land_hole &= ~sea
    out, filled = _normalized_fill(values, valid, reach_cells)
    filled &= land_hole
    covered = valid | filled
    out = numpy.where(covered, out, values).astype(numpy.float32)
    if sea is not None:
        sea_hole = inside & ~valid & sea
        if sea_hole.any() and covered.any():
            # twice the reach: the hand-back feather that follows runs
            # inside the covered region, and must end out at sea, not at
            # the waterline
            near = (ndimage.distance_transform_edt(~covered)
                    <= 2 * reach_cells)
            levelled = sea_hole & near
            out[levelled] = SEA_LEVEL_M
            covered = covered | levelled
    relax_filled(out, filled, covered)
    return out, covered


def relax_filled(values, filled, covered, sweeps=RELAX_SWEEPS):
    """Relax ``values`` (in place) at the ``filled`` cells whose four
    neighbours are all ``covered``: Jacobi sweeps of the 4-neighbour mean,
    the valid (and sea-levelled) cells held fixed.  Converges to the
    harmonic fill, exact on a plane; a gap between the lidar's last land
    and the sea-levelled shore ramps down to sea level."""
    (rows, cols) = values.shape
    if rows < 3 or cols < 3 or not filled.any():
        return values
    interior = numpy.zeros_like(filled)
    interior[1:-1, 1:-1] = (
        filled[1:-1, 1:-1] & covered[:-2, 1:-1] & covered[2:, 1:-1]
        & covered[1:-1, :-2] & covered[1:-1, 2:])
    index = numpy.flatnonzero(interior)
    if not len(index):
        return values
    flat = values.reshape(-1)
    for _sweep in range(int(sweeps)):
        flat[index] = 0.25 * (flat[index - 1] + flat[index + 1]
                              + flat[index - cols] + flat[index + cols])
    return values


def footprint_mask(boxes, grid_x, grid_y):
    """Boolean ``(len(grid_y), len(grid_x))`` mask of the cell centres
    inside any ``(west, south, east, north)`` box (EPSG:4326 degrees).
    ``grid_x`` ascends, ``grid_y`` descends (north to south)."""
    mask = numpy.zeros((len(grid_y), len(grid_x)), dtype=bool)
    grid_x = numpy.asarray(grid_x)
    neg_y = -numpy.asarray(grid_y)
    for (west, south, east, north) in boxes:
        c0 = int(numpy.searchsorted(grid_x, west, side="left"))
        c1 = int(numpy.searchsorted(grid_x, east, side="right"))
        r0 = int(numpy.searchsorted(neg_y, -north, side="left"))
        r1 = int(numpy.searchsorted(neg_y, -south, side="right"))
        if c0 < c1 and r0 < r1:
            mask[r0:r1, c0:c1] = True
    return mask


def raster_members(path):
    """``[(box, posting_m)]`` for every source raster of ``path`` (a VRT's
    members, or the raster itself): its ``(west, south, east, north)``
    box (EPSG:4326 degrees) and north-south posting in metres.  GDAL."""
    from osgeo import gdal

    dataset = gdal.Open(path)
    if dataset is None:
        return []
    files = [name for name in (dataset.GetFileList() or [])
             if not name.lower().endswith(".vrt")]
    dataset = None
    boxes = []
    for name in files or [path]:
        member = gdal.Open(name)
        if member is None:
            continue
        (x0, dx, _r1, y0, _r2, dy) = member.GetGeoTransform()
        x1 = x0 + dx * member.RasterXSize
        y1 = y0 + dy * member.RasterYSize
        boxes.append(((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)),
                      abs(dy) * GEO.lat_to_m))
        member = None
    return boxes
