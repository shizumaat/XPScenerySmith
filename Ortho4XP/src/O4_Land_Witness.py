"""Offline land witness: does a lon/lat geometry hold land? (#1731)

Reads only base elevation files already on disk (``<tile>.tif``, the
Viewfinder ``<tile>.hgt``, or the configured base source's 90 m cache
file) — never a download, except through :func:`fetch_elevation`, which
the extract chooser calls when a verdict is unknown: it fetches the base
file the tile build downloads anyway, only earlier (#2234).  A cell the world mask
calls ocean-only is sea without a read.  Answers ``True`` (a post above
sea level lies inside), ``False`` (every post inside is at or below sea
level), or ``None`` (a cell's elevation is not on disk or unreadable):
callers treat ``None`` as "may hold land".

:func:`base_heights` reads the same files as heights: the provider-fill
mask's base witness (#2337).
"""

import math
import os
from functools import lru_cache
from typing import Optional

import numpy
import O4_DEM_Utils as DEM
import O4_File_Names as FNAMES

# Posts sampled every _STRIDE (about 90 m at 1" resolution): a speck of
# land smaller than that is not worth an Overpass fallback.
_STRIDE = 3


@lru_cache(maxsize=8)
def _land_posts(lat: int, lon: int):
    """(lons, lats) of the cell's above-sea-level posts; an empty pair
    for an ocean-only cell; ``None`` when no elevation is on disk."""
    if not DEM.tile_is_land(lat, lon):
        return (numpy.empty(0), numpy.empty(0))
    posts = _read_base_posts(lat, lon)
    if posts is None:
        return None
    (x0, y0, x1, y1, alt) = posts
    (ny, nx) = alt.shape
    sub = alt[::_STRIDE, ::_STRIDE]
    rows, cols = numpy.nonzero(sub > 0)
    lons = x0 + cols * _STRIDE * (x1 - x0) / (nx - 1)
    lats = y1 - rows * _STRIDE * (y1 - y0) / (ny - 1)
    return (lons, lats)


def _read_base_posts(lat: int, lon: int):
    """``(x0, y0, x1, y1, heights)`` of a cell's base elevation on disk
    (voids NaN), ``None`` when there is none or it is unreadable."""
    for path in _elevation_paths(lat, lon):
        if not path or not os.path.isfile(path):
            continue
        try:
            (epsg, x0, y0, x1, y1, nodata, _nx, _ny, alt) = \
                DEM.read_elevation_from_file(path, lat, lon)
        except Exception:
            return None
        if epsg != 4326 or alt is None:
            return None
        if x0 == 0 and y0 == 0 and x1 <= 1 and y1 <= 1:   # .hgt: relative
            (x0, x1, y0, y1) = (x0 + lon, x1 + lon, y0 + lat, y1 + lat)
        alt[alt == nodata] = numpy.nan
        return (x0, y0, x1, y1, alt)
    return None


_base_posts = lru_cache(maxsize=2)(_read_base_posts)


def base_heights(lons, lats, fetch=False):
    """The base DEM (bilinear) over the grid ``lats`` x ``lons`` as
    float32, NaN where it is void, not on disk or the cell is ocean-only;
    ``None`` when it reads nothing.  ``fetch``: download the base file of
    a cell that has none (:func:`fetch_elevation`)."""
    (lons, lats) = (numpy.asarray(lons), numpy.asarray(lats))
    if not lons.size or not lats.size:
        return None
    box = (float(lats.min()), float(lons.min()),
           float(lats.max()), float(lons.max()))
    out = numpy.full((lats.size, lons.size), numpy.nan, numpy.float32)
    for (lat, lon) in _cells(box):
        if not DEM.tile_is_land(lat, lon):
            continue
        posts = _base_posts(lat, lon)
        if posts is None and fetch and fetch_elevation(
                (lat, lon, lat + 1, lon + 1)):
            _base_posts.cache_clear()
            posts = _base_posts(lat, lon)
        if posts is None:
            continue
        (x0, y0, x1, y1, alt) = posts
        rows = numpy.flatnonzero((lats >= lat) & (lats <= lat + 1))
        columns = numpy.flatnonzero((lons >= lon) & (lons <= lon + 1))
        if not rows.size or not columns.size:
            continue
        (ny, nx) = alt.shape
        fx = numpy.clip((lons[columns] - x0) * (nx - 1) / (x1 - x0),
                        0, nx - 1)
        fy = numpy.clip((y1 - lats[rows]) * (ny - 1) / (y1 - y0), 0, ny - 1)
        ix = numpy.minimum(fx.astype(int), nx - 2)
        iy = numpy.minimum(fy.astype(int), ny - 2)
        rx = (fx - ix).astype(numpy.float32)[None, :]
        ry = (fy - iy).astype(numpy.float32)[:, None]
        block = alt[iy.min():iy.max() + 2, ix.min():ix.max() + 2]
        (iy, ix) = (iy - iy.min(), ix - ix.min())
        (top, bottom) = (block[iy], block[iy + 1])
        out[numpy.ix_(rows, columns)] = (
            (1 - ry) * ((1 - rx) * top[:, ix] + rx * top[:, ix + 1])
            + ry * ((1 - rx) * bottom[:, ix] + rx * bottom[:, ix + 1]))
    return out if numpy.isfinite(out).any() else None


def _base_cache_path(lat: int, lon: int) -> Optional[str]:
    """The configured base source's whole-cell cache file (90 m tier,
    what ``elevation_level`` auto builds read), or ``None``."""
    try:
        import O4_Airport_Elevation_Insets as PROVIDERS

        definition = PROVIDERS.resolve_base_definition(
            lat, lon, DEM.base_elevation_source, prefer_coarse=True)
        strategy = PROVIDERS.ACCESS_STRATEGIES.get(
            (definition or {}).get("access_strategy"))
        cache_path_of = getattr(strategy(), "tile_cache_path", None) \
            if strategy else None
        return cache_path_of(definition, lat, lon) if cache_path_of else None
    except Exception:
        return None


def _elevation_paths(lat: int, lon: int) -> tuple:
    return (FNAMES.generic_tif(lat, lon), FNAMES.viewfinderpanorama(lat, lon),
            _base_cache_path(lat, lon))


def _cells(bounding_box):
    """Integer (lat, lon) cells a ``(lat_min, lon_min, lat_max, lon_max)``
    box touches."""
    (lat_min, lon_min, lat_max, lon_max) = bounding_box
    return [(lat, lon)
            for lat in range(math.floor(lat_min), math.ceil(lat_max))
            for lon in range(math.floor(lon_min), math.ceil(lon_max))]


def fetch_elevation(bounding_box) -> bool:
    """Download the configured base elevation of every LAND cell the box
    touches whose witness verdict is unknown (#2234: on a first build the
    elevation arrives after the OSM step).  The same file the tile build
    fetches for its own cell and 3x3 neighbourhood, fetched earlier.
    True when a fetch made a cell readable."""
    fetched = False
    for (lat, lon) in _cells(bounding_box):
        if not DEM.tile_is_land(lat, lon) or \
                _land_posts(lat, lon) is not None:
            continue
        try:
            DEM.ensure_elevation(DEM.base_elevation_source, lat, lon,
                                 verbose=False, prefer_coarse=True)
        except Exception:
            continue
        _land_posts.cache_clear()
        fetched = fetched or _land_posts(lat, lon) is not None
    return fetched


def land_points(geometry):
    """(lons, lats) of every sampled land post inside ``geometry``, or
    ``None`` when any cell it touches has no readable elevation."""
    try:
        import shapely

        if geometry.is_empty:
            return (numpy.empty(0), numpy.empty(0))
        (lon_min, lat_min, lon_max, lat_max) = geometry.bounds
        shapely.prepare(geometry)
        (all_lons, all_lats) = ([], [])
        for lat in range(math.floor(lat_min), math.ceil(lat_max)):
            for lon in range(math.floor(lon_min), math.ceil(lon_max)):
                posts = _land_posts(lat, lon)
                if posts is None:
                    return None
                (lons, lats) = posts
                if lons.size:
                    inside = shapely.contains_xy(geometry, lons, lats)
                    all_lons.append(lons[inside])
                    all_lats.append(lats[inside])
        if not all_lons:
            return (numpy.empty(0), numpy.empty(0))
        return (numpy.concatenate(all_lons), numpy.concatenate(all_lats))
    except Exception:
        return None


def holds_land(geometry) -> Optional[bool]:
    """True / False / None (unknown) for land inside ``geometry``."""
    try:
        import shapely

        if geometry.is_empty:
            return False
        (lon_min, lat_min, lon_max, lat_max) = geometry.bounds
        shapely.prepare(geometry)
        unknown = False
        for lat in range(math.floor(lat_min), math.ceil(lat_max)):
            for lon in range(math.floor(lon_min), math.ceil(lon_max)):
                posts = _land_posts(lat, lon)
                if posts is None:
                    unknown = True
                    continue
                (lons, lats) = posts
                if lons.size and shapely.contains_xy(
                        geometry, lons, lats).any():
                    return True
        return None if unknown else False
    except Exception:
        return None
