"""The part of a fetch box the caller needs (#2335, owner 2026-11-29T22:57Z).

A coastline band cell is a 0.1 degree square, mostly open sea around a
small island; the band only needs the shore strip -- the land within the
band's reach of the coastline and a margin of sea at the shoreline.  The
caller states that strip for one fetch::

    with needing(strip_wgs84):
        fetch_inset(definition, cell_box, resolution_m, path)

and a strategy that splits its box into sub-requests (WCS windows,
exportImage chunks) or lists index tiles by footprint asks
:func:`box_needed` of each and skips the ones outside the strip.  What is
skipped is never fetched and reads as NODATA in the warped raster (the
base elevation source stands there), never 0 m.

The strip is held per thread (a :class:`contextvars.ContextVar`): the
ring and band walks fetch cells from worker threads, each inside its own
``needing``.  No strip set -> every box is needed (every other caller is
unchanged).
"""

from __future__ import annotations

import contextlib
import contextvars

__all__ = ["needing", "box_needed"]

_NEEDED = contextvars.ContextVar("elevation_needed_area", default=None)


class _Need:
    """One fetch's needed area, and whether a strategy read it."""

    def __init__(self, prepared):
        self.prepared = prepared
        self.limited = False


@contextlib.contextmanager
def needing(area_wgs84):
    """Within the block, fetches need only ``area_wgs84`` (a shapely
    geometry in EPSG:4326 degrees); ``None`` needs everything.  Yields
    the need: ``limited`` says whether a strategy asked :func:`box_needed`
    under an area (one that never did fetched the whole box)."""
    need = _Need(None)
    if area_wgs84 is not None:
        from shapely.prepared import prep

        need.prepared = prep(area_wgs84)
    token = _NEEDED.set(need)
    try:
        yield need
    finally:
        _NEEDED.reset(token)


def box_needed(box, source_epsg=4326):
    """True when the ``(x_min, y_min, x_max, y_max)`` box (in
    ``source_epsg`` units) meets the needed area, or when none is set.

    A projected box is taken back to EPSG:4326 as the envelope of its
    four corners -- never smaller than the box, so the test only errs
    towards fetching.
    """
    need = _NEEDED.get()
    if need is None or need.prepared is None:
        return True
    need.limited = True
    prepared = need.prepared
    from shapely.geometry import box as shapely_box

    return prepared.intersects(
        shapely_box(*_wgs84_envelope(box, source_epsg)))


def _wgs84_envelope(box, source_epsg):
    source_epsg = int(source_epsg)
    if source_epsg == 4326:
        return tuple(box)
    from osgeo import osr

    source = osr.SpatialReference()
    source.ImportFromEPSG(source_epsg)
    source.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    wgs84 = osr.SpatialReference()
    wgs84.ImportFromEPSG(4326)
    wgs84.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    transform = osr.CoordinateTransformation(source, wgs84)
    (x_min, y_min, x_max, y_max) = box
    points = [transform.TransformPoint(x, y)[:2]
              for (x, y) in ((x_min, y_min), (x_min, y_max),
                             (x_max, y_min), (x_max, y_max))]
    longitudes = [point[0] for point in points]
    latitudes = [point[1] for point in points]
    return (min(longitudes), min(latitudes), max(longitudes), max(latitudes))
