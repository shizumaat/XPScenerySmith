"""A coastline band cell its first source covers only in part (#2351).

The walk of the ladder stops at the first source that holds data over at
least the minimum share of the cell's shore strip, so a source reaching a
tenth of the strip left nine tenths on the base elevation.  Here the later
sources of the SAME order are asked for what is still missing, and for
nothing else (the needed area of the request is the hole), until the land
of the strip has data or the ladder ends.  What is baked of such a source
is its raster cut to the hole (:func:`cut_to_hole`), UNDER the first one
in the band's mosaic: it shows only where that one holds nothing.

A HOLE is ground the first source did not survey, a block of samples with
no data in it.  The speckle of a lidar (no return under trees, water,
steep faces) is none: :mod:`O4_Layer_Shore_Fill` smooths it, and another
source's heights in it would be the spikes #2326 ended.

The strip's margin of sea is not judged -- a lidar ends at the water -- and
a stand-in (a global or surface model, ``stands_in``) fills nothing: the
base elevation stands there, feathered, where a fill is a hard edge.

What a hole was answered is kept apart from the cell's own negatives: no
data in the hole says nothing about the rest of the strip.  Same files,
same hole, same question (:func:`question`), so a second build asks nobody.
"""

from __future__ import annotations

import hashlib
import os

import numpy

__all__ = ["complete_cell", "cut_to_hole", "hole_in", "question"]

#: Samples per axis of the holes' reading, and of one block of a hole.
_SAMPLES = 512
_BLOCK = 8
#: The metadata item naming the hole and the raster a cut was made for.
_CUT_ITEM = "O4_FILLS_HOLE"


def hole_in(paths, box, needed, land):
    """What the rasters ``paths`` (of one cell, ``box``) together lack of
    the shore strip ``needed``: an EPSG:4326 geometry, or ``None`` when
    they lack no more than the minimum share of its ``land`` (of the strip
    itself when no land is known).  The hole reaches one block into its
    half-covered border, which no smoothing fills either."""
    import shapely
    from scipy import ndimage

    import O4_Airport_Elevation_Insets as INSETS
    from elevation_access import warp

    judged = needed if land is None else needed.intersection(land)
    (longitudes, latitudes, valid) = warp.valid_samples(
        paths[0], _SAMPLES, _SAMPLES)
    for path in paths[1:]:
        valid = valid | warp.valid_samples(path, _SAMPLES, _SAMPLES)[2]
    grid = numpy.meshgrid(longitudes, latitudes)
    shapely.prepare(judged)
    inside = shapely.contains_xy(judged, *grid)
    count = _SAMPLES // _BLOCK

    def by_block(samples):
        return samples.reshape(count, _BLOCK, count, _BLOCK).any(axis=(1, 3))

    empty = ~by_block(valid)
    lacking = inside & numpy.kron(
        empty, numpy.ones((_BLOCK, _BLOCK), dtype=bool))
    if lacking.sum() <= INSETS.INSET_MIN_VALID_FRAC * inside.sum():
        return None
    shapely.prepare(needed)
    blocks = by_block(shapely.contains_xy(needed, *grid) & ~valid) & \
        ndimage.binary_dilation(empty, numpy.ones((3, 3), dtype=bool))
    (west, south, east, north) = box
    (width, height) = ((east - west) / len(blocks),
                       (north - south) / len(blocks))
    (rows, columns) = numpy.nonzero(blocks)
    return shapely.unary_union(shapely.box(
        west + columns * width, north - (rows + 1) * height,
        west + (columns + 1) * width, north - rows * height,
    )).intersection(needed)


def question(hole):
    """The identity of one hole, as the band's stamp records it."""
    return hashlib.sha256(
        ("%.6f,%.6f,%.6f,%.6f,%.9f" % (*hole.bounds, hole.area)).encode()
    ).hexdigest()[:16]


def cut_to_hole(path, hole):
    """``path``'s raster with data in the hole alone: the file the band's
    mosaic reads, beside it, written when it is not there for this very
    hole and raster.  ``None`` where nothing may be written."""
    import O4_Elevation_Level as ELEVATION_LEVEL
    from elevation_access import fetch_scratch
    from elevation_access.downloads import _write_refused_by_armed_guard
    from elevation_access.gdal_support import gdal

    cut = os.path.splitext(path)[0] + "_fill.tif"
    state = "%s:%d" % (question(hole), os.stat(path).st_mtime_ns)
    if os.path.isfile(cut) and gdal.Open(
            cut).GetMetadataItem(_CUT_ITEM) == state:
        return cut
    if _write_refused_by_armed_guard(cut):
        return None
    scratch = fetch_scratch.scratch_destination(cut)
    try:
        source = gdal.Open(path)
        target = gdal.GetDriverByName("GTiff").Create(
            scratch, source.RasterXSize, source.RasterYSize, 1,
            gdal.GDT_Float32,
            options=["COMPRESS=DEFLATE", "PREDICTOR=3", "TILED=YES"])
        target.SetGeoTransform(source.GetGeoTransform())
        target.SetProjection(source.GetProjection())
        target.SetMetadataItem(_CUT_ITEM, state)
        (x0, dx, _rx, y0, _ry, dy) = source.GetGeoTransform()
        (band, out) = (source.GetRasterBand(1), target.GetRasterBand(1))
        nodata = band.GetNoDataValue()
        out.SetNoDataValue(nodata)
        longitudes = x0 + (numpy.arange(source.RasterXSize) + 0.5) * dx
        latitudes = y0 + (numpy.arange(source.RasterYSize) + 0.5) * dy
        for top in range(0, source.RasterYSize, 512):
            values = band.ReadAsArray(
                0, top, source.RasterXSize,
                min(512, source.RasterYSize - top))
            keep = ELEVATION_LEVEL._region_strip_mask(
                hole.wkt, longitudes, latitudes, top, top + len(values),
                dx, -dy)
            out.WriteArray(numpy.where(keep, values, nodata), 0, top)
        source = target = band = out = None
        fetch_scratch.land(scratch, cut)
    finally:
        fetch_scratch.discard(scratch)
    return cut


def complete_cell(cell, box, land, ask, passed_over, asked):
    """Fill what the answered ``cell`` lacks of its shore strip.

    ``ask(source, hole)`` puts one source's raster on disk: True, False (a
    clean no) or ``None`` (a failure, asked again by the next build).
    ``passed_over(source)``: it fills nothing (a stand-in, or a recorded
    negative of this cell).
    ``asked`` ``{stem: question}`` holds the clean noes and is extended.
    Sets ``cell["fills"]`` (the sources, first one uppermost, each with
    its ``cut``) and
    ``cell["parts"]`` (``{stem: the strip's part it answers}``, the first
    source included); neither for a cell that lacks nothing."""
    needed = cell.get("needed_area")
    if needed is None or needed.is_empty:
        return
    paths = [cell["path"]]
    hole = hole_in(paths, box, needed, land)
    if hole is None:
        return
    sources = cell["sources"]
    stems = [source["stem"] for source in sources]
    cell["fills"] = []
    # the border the hole takes in is the first source's all the same
    border = (box[2] - box[0]) * _BLOCK / _SAMPLES
    cell["parts"] = {cell["stem"]: needed.difference(hole.buffer(-border))}
    for source in sources[stems.index(cell["stem"]) + 1:]:
        (stem, the_hole) = (source["stem"], question(hole))
        if source["path"] in paths or passed_over(source) or \
                asked.get(stem) == the_hole:
            continue
        answer = ask(source, hole)
        if answer is False:
            asked[stem] = the_hole
        if not answer or not os.path.isfile(source["path"]):
            continue
        cut = cut_to_hole(source["path"], hole)
        if cut is None:
            continue
        paths.append(cut)
        cell["fills"].append(dict(source, cut=cut))
        left = hole_in(paths, box, needed, land)
        cell["parts"][stem] = hole if left is None else hole.difference(
            left.buffer(-border))
        hole = left
        if hole is None:
            return
