"""The curv_tol weight a densified grid owes to its data's own posting.

Spec ``docs/specs/coastline-band-mesh-detail-spec.md`` (#2326, #2317).

Triangle4XP reads curvature off the working raster by finite differences
at the grid posting (``Utils/src/Triangle4XP.c``, ``hme``).  Where the
raster holds only base data upsampled bilinearly onto a finer grid, the
surface is piecewise bilinear and its second difference at a knot line is
``slope jump / posting``: refining the grid alone multiplies the curvature
the mesher sees.  MEASURED on +22-160 (90 m base, 1/9 arc-second grid
raised by a 1 m coastline band): the 60 m-block curvature maximum over
base-only mountains reads 0.082 at 3.43 m, 0.024 at 10.29 m and 0.0056 at
30.87 m -- the stop edge at curvature_tol 2 falls from 83 m to 24 m with
no new data.  On a triangle-bound tile that budget is taken from the
places the fine data is.

THE RULE: when a layer raises the working grid past the factor the tile
would have had without it (the HISTORIC factor: airport insets alone),
each 0.001 degree weight cell is multiplied by
``grid posting / max(grid posting, min(historic posting, finest data))``
-- the curvature it would have read at the posting its data honestly
carries, never more than the historic grid gave.  Cells under data at
least as fine as the grid keep their weight (1); a tile whose grid is
its historic grid is untouched, byte for byte.
"""

from __future__ import annotations

import numpy

import O4_UI_Utils as UI

#: The weight map Triangle4XP reads is 1001 x 1001 cells per tile.
WEIGHT_CELLS = 1001


def box_cell_slices(tile, box):
    """``(rows, columns)`` slices of the weight map under ``box``
    (``(west, south, east, north)``, EPSG:4326), or ``None`` when the box
    misses the tile.  The airport rectangle's cell arithmetic."""
    (west, south, east, north) = box
    colmin = max(round((west - tile.lon) * 1000), 0)
    colmax = min(round((east - tile.lon) * 1000), 1000)
    rowmin = max(round((tile.lat + 1 - north) * 1000), 0)
    rowmax = min(round((tile.lat + 1 - south) * 1000), 1000)
    if colmin > colmax or rowmin > rowmax:
        return None
    return (slice(rowmin, rowmax + 1), slice(colmin, colmax + 1))


def finer_data_boxes(tile):
    """``[(box, posting_m)]`` of the layers the working raster carries
    above the base: the tile-wide overlay or coastline band (each member
    raster) and the airport insets.  Disk-state driven, like the bake."""
    import O4_Airport_Elevation_Insets as INSETS
    import O4_Elevation_Level as ELEVATION_LEVEL
    import O4_Layer_Shore_Fill as SHORE_FILL

    boxes = []
    plan = ELEVATION_LEVEL.resolve_tile_overlay_plan(tile)
    if plan and plan.get("path"):
        boxes.extend(SHORE_FILL.raster_members(plan["path"]))
    try:
        boxes.extend((box, resolution_m) for (box, resolution_m, _path)
                     in INSETS.baked_inset_boxes(tile))
    except Exception as error:                             # pragma: no cover
        UI.vprint(1, "   WARNING: inset boxes unreadable for the data"
                  " posting weights:", str(error))
    return boxes


def _posting_multiplier(tile, grid_factor, historic_factor, boxes):
    """The ``WEIGHT_CELLS``-square multiplier of the module rule, or
    ``None`` when the grid is not finer than the historic grid."""
    import O4_Elevation_Level as ELEVATION_LEVEL

    if grid_factor <= historic_factor:
        return None
    grid_m = ELEVATION_LEVEL.grid_posting_metres(grid_factor)
    historic_m = ELEVATION_LEVEL.grid_posting_metres(historic_factor)
    posting = numpy.full((WEIGHT_CELLS, WEIGHT_CELLS), historic_m,
                         dtype=numpy.float32)
    for (box, posting_m) in boxes:
        if not posting_m or posting_m >= historic_m:
            continue
        cells = box_cell_slices(tile, box)
        if cells is None:
            continue
        numpy.minimum(posting[cells], numpy.float32(posting_m),
                      out=posting[cells])
    return (numpy.float32(grid_m)
            / numpy.maximum(posting, numpy.float32(grid_m)))


def apply_data_posting_weights(tile, weight_array):
    """Multiply ``weight_array`` by :func:`_posting_multiplier` for the
    tile's working grid (``tile.working_grid_factor`` /
    ``tile.historic_working_grid_factor``, set by the densification).
    Returns the number of cells lowered; never raises."""
    grid_factor = int(getattr(tile, "working_grid_factor", 1) or 1)
    historic_factor = getattr(tile, "historic_working_grid_factor", None)
    if historic_factor is None or grid_factor <= int(historic_factor):
        return 0
    try:
        multiplier = _posting_multiplier(
            tile, grid_factor, int(historic_factor), finer_data_boxes(tile))
    except Exception as error:
        UI.vprint(1, "   WARNING: data posting weights skipped:", str(error))
        return 0
    if multiplier is None:
        return 0
    lowered = int((multiplier < 1).sum())
    weight_array *= multiplier
    UI.vprint(
        1, "-> Modifying curv_tol weight map by data posting: the 1/%d"
        " arc-second grid reads base-only ground at its historic 1/%d"
        " arc-second curvature (%d cells, x%.2f)." % (
            grid_factor, int(historic_factor), lowered,
            float(multiplier.min())))
    return lowered
