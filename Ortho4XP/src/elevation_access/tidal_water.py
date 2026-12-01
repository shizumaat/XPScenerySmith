"""Tidal water: a finer layer's samples over a river the sea fills are not
ground (#2363 R1w; RULINGS 2026-09-09m, WATER IS A DATUM).

A lidar layer holds no return from water.  A provider that answers there
from a coarser nationwide layer (the 5 m layer's holes filled from a 10 m
one) draws the estuary as a smooth ramp from bank to bank: RJTT's inset
holds 3.45 km2 of the river beside the airport, 47 % of it over 3 m (max
7.6), where the base DEM reads 0.  The mesh levels SEA to zero but only
smooths INLAND water, so the river was drawn at 3-4 m, over the airport's
own shore.

THE RULE.  A BODY (one connected polygon of the tile's mapped INLAND
water) that meets the tile's sea is TIDAL where the BASE DEM reads it at
the sea's level: block by block (``BLOCK_M``), the base's median over the
body's postings there at most ``TIDAL_CAP_M`` -- a mapped river climbs
inland (the Tama stands 20 m up 25 km from its mouth, one polygon), and
there it keeps its layers.  A tidal posting that a finer layer -- the tile
overlay, a ring, an airport inset -- RAISED over the base and over
``TIDAL_CAP_M`` takes the base's value, from the sea's level to
``TIDAL_CAP_M`` (a base void's spike is no water).

Kept: an airport's own ground (``grounds``: its boundary grown by
``GROUND_DEG``) -- a pad or a pier may stand in mapped water, and no patch
vertex moves; a posting beside the body's edge, a corner of the bank's own
cells; a posting at the sea's level or lower than the base.  A tile no
finer layer touches is byte-identical.

:func:`plan` reads the bodies on the pure base (after densification,
before any bake) and :func:`apply` caps the raster after the last inset.
Both read the raster and the cached water only: the same on every build,
no file written.
"""
from __future__ import annotations

import numpy
import O4_Geo_Utils as GEO

__all__ = ["MEET_DEG", "TIDAL_CAP_M", "apply", "plan"]

#: The highest the sea's level is read in a tidal body (metres).
TIDAL_CAP_M = 0.5
#: A body this near the sea meets it (degrees, about 2 m).
MEET_DEG = 2e-5
#: The block a body is judged tidal in (metres).
BLOCK_M = 500.0
#: An airport's ground reaches this far past its boundary (degrees, about
#: 11 m; the posting beside it is kept as any edge's is).
GROUND_DEG = 1e-4
#: A posting this far over the base was raised by a finer layer (metres).
RAISED_M = 0.05


def _bodies(sea, water, grounds=()):
    """The connected bodies of ``water`` that meet ``sea``, less the
    ``grounds`` (tile-relative geometries, or None)."""
    if water is None or water.is_empty or sea is None or sea.is_empty:
        return []
    import shapely

    bodies = [g for g in shapely.get_parts(water) if g.geom_type == "Polygon"]
    shapely.prepare(sea)
    out = []
    for body in bodies:
        if not shapely.dwithin(sea, body, MEET_DEG):
            continue
        for ground in grounds:
            ground = ground.buffer(GROUND_DEG)
            if body.intersects(ground):
                body = body.difference(ground)
        out += [g for g in shapely.get_parts(body) if g.geom_type == "Polygon"]
    return out


def _postings(dem, body):
    """``(rows, columns)`` of ``dem``'s postings inside ``body`` with all
    eight neighbours (the bank's own cells read none of them)."""
    from PIL import Image, ImageDraw
    from scipy.ndimage import binary_erosion

    x_step = (dem.x1 - dem.x0) / (dem.nxdem - 1)
    y_step = (dem.y1 - dem.y0) / (dem.nydem - 1)
    (west, south, east, north) = body.bounds
    c0 = max(int(numpy.floor((west - dem.x0) / x_step)), 0)
    c1 = min(int(numpy.ceil((east - dem.x0) / x_step)), dem.nxdem - 1)
    r0 = max(int(numpy.floor((dem.y1 - north) / y_step)), 0)
    r1 = min(int(numpy.ceil((dem.y1 - south) / y_step)), dem.nydem - 1)
    none = numpy.zeros(0, dtype=numpy.int32)
    if c1 < c0 or r1 < r0:
        return none, none
    image = Image.new("1", (c1 - c0 + 1, r1 - r0 + 1), 0)
    draw = ImageDraw.Draw(image)
    for (ring, fill) in [(body.exterior, 1)] + [(r, 0) for r in body.interiors]:
        xy = numpy.asarray(ring.coords)[:, :2]
        columns = (xy[:, 0] - dem.x0) / x_step - c0
        rows = (dem.y1 - xy[:, 1]) / y_step - r0
        draw.polygon(list(zip(columns.tolist(), rows.tolist(), strict=True)), fill=fill)
    inside = binary_erosion(numpy.asarray(image), numpy.ones((3, 3), bool))
    rows, columns = numpy.nonzero(inside)
    return (rows + r0).astype(numpy.int32), (columns + c0).astype(numpy.int32)


def _at_sea_level(dem, rows, columns, base):
    """Which postings stand in a block (``BLOCK_M``) the base reads at the
    sea's level: its median over the body's postings there."""
    from scipy.ndimage import median

    step = (dem.y1 - dem.y0) / (dem.nydem - 1) * GEO.lat_to_m
    span = max(int(round(BLOCK_M / step)), 1)
    blocks = (rows // span).astype(numpy.int64) * (dem.nxdem // span + 1) + columns // span
    (names, at) = numpy.unique(blocks, return_inverse=True)
    return numpy.asarray(median(base, at, numpy.arange(len(names))))[at] <= TIDAL_CAP_M


def plan(dem, sea, water, grounds=()):
    """THE RULE's bodies read on the pure base ``dem``: ``(rows, columns,
    level)`` of every posting of a tidal body, ``level`` the value a raised
    one takes -- or ``None`` with no tidal body.  Held on
    ``dem.tidal_water`` for :func:`apply`."""
    dem.tidal_water = None
    if getattr(dem, "alt_dem", None) is None:
        return None
    out = []
    for body in _bodies(sea, water, grounds):
        rows, columns = _postings(dem, body)
        base = dem.alt_dem[rows, columns]
        read = numpy.isfinite(base) & (base != dem.nodata)
        (rows, columns, base) = (rows[read], columns[read], base[read])
        if len(rows):
            tidal = _at_sea_level(dem, rows, columns, base)
            if tidal.any():
                out.append((rows[tidal], columns[tidal], base[tidal]))
    if out:
        dem.tidal_water = tuple(numpy.concatenate(a) for a in zip(*out, strict=True))
    return dem.tidal_water


def apply(dem):
    """Cap ``dem.alt_dem`` in place by its :func:`plan`; the postings
    capped."""
    held = getattr(dem, "tidal_water", None)
    if not held or dem.alt_dem is None:
        return 0
    (rows, columns, base) = held
    now = dem.alt_dem[rows, columns]
    hit = (now != dem.nodata) & (now > TIDAL_CAP_M) & (now > base + RAISED_M)
    dem.alt_dem[rows[hit], columns[hit]] = numpy.clip(base[hit], 0.0, TIDAL_CAP_M)
    return int(hit.sum())
