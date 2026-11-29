"""The coastline band's SHORE STRIP: the part of the tile the band needs.

#2335 (owner 2026-11-29T22:57Z, "smarter downloading"): a band cell is a
0.1 degree square, and around a small island most of it is open sea.  The
band only needs the land within its reach (``elevation_coastline_band_km``)
of the coastline, plus a margin of sea at the shoreline for the shore fit
(:mod:`O4_Layer_Shore_Fill` reaches a few feathers past the waterline).
The fetch of each cell is told that strip
(:mod:`elevation_access.needed_area`) and skips the sub-requests and index
tiles outside it; the ring trim reads the same strip, so a ring is not
trimmed where the band now carries no data.
"""

from __future__ import annotations

__all__ = ["shore_strip", "cell_strip"]

#: Buffer resolution (segments per quarter circle); the strip only gates
#: whole sub-requests, so a coarse round-off is plenty.
_BUFFER_RESOLUTION = 4


def shore_strip(coastline, lat, lon, reach_m, margin_m, sea_wkt=None):
    """The strip as an EPSG:4326 shapely geometry, or ``None`` when the
    coastline is empty.

    ``coastline`` is TILE-RELATIVE degrees (``O4_OSM_Utils.
    OSM_to_MultiLineString``).  The strip is the coastline buffered by
    ``reach_m``, less the sea (``sea_wkt``, EPSG:4326) beyond ``margin_m``
    of the shoreline; with no sea known, the whole buffer.
    """
    from shapely import wkt as shapely_wkt
    from shapely.affinity import scale, translate

    import O4_Geo_Utils as GEO

    if coastline is None or coastline.is_empty:
        return None
    x_metres = GEO.lon_to_m(lat + 0.5)
    y_metres = GEO.lat_to_m
    metric = scale(coastline, xfact=x_metres, yfact=y_metres,
                   origin=(0.0, 0.0))

    def _degrees(geometry):
        return translate(
            scale(geometry, xfact=1.0 / x_metres, yfact=1.0 / y_metres,
                  origin=(0.0, 0.0)),
            xoff=lon, yoff=lat)

    reach = _degrees(metric.buffer(reach_m, resolution=_BUFFER_RESOLUTION))
    if not sea_wkt:
        return reach
    near = _degrees(metric.buffer(margin_m, resolution=_BUFFER_RESOLUTION))
    sea = shapely_wkt.loads(sea_wkt)
    return reach.difference(sea).union(near)


def cell_strip(strip, box):
    """``strip`` within the ``(west, south, east, north)`` box: ``None``
    for no strip (the whole box is needed), an EMPTY geometry when the
    box holds none of it."""
    from shapely.geometry import box as shapely_box

    if strip is None:
        return None
    return strip.intersection(shapely_box(*box))
