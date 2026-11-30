"""Composite DATED elevation strips from a STAC search, newest first.

The ``stac_dated_strips`` access strategy
(:class:`StacDatedStripsStrategy`), shipped with ARCTICDEM2M.elv (PGC
ArcticDEM v4.1 2 m strips).  A strip collection is not a mosaic: each item
is one stereo pair's surface model on its acquisition date, with a
quality bitmask beside it, and many strips overlap the same ground.  A
mosaic built years ago predates whatever was built since (Nuuk's new
runway, opened 2024, is in the strips and not in the 2023 mosaic), so this
strategy builds its own:

1. search the box (the ``stac`` strategy's search, plus the definition's
   optional ``search_datetime`` interval);
2. order the strips NEWEST FIRST by acquisition date;
3. read each strip's surface model and bitmask over the box; a cell is
   valid where the bitmask is 0 (PGC: edge, water and cloud are bits);
4. fill only the cells no newer strip filled, until every cell is filled
   or the strips run out (``max_strips`` bounds the reads).

THE QUALITY MASK BEFORE THE WARP (#2338).  With ``quality_mask_drop_bits``
(PGC's bitmask: 1 edge, 2 water, 4 cloud) each strip's DEM window is read
on its NATIVE grid and the pixels carrying any of those bits are set to
nodata before the bilinear warp, so a stereo blunder over the sea (tens
to hundreds of metres, unflagged in the DEM itself) can no longer bleed
into the valid shore cells beside it; the post-warp test then reads the
same bits.  Without the key a cell is valid where the bitmask is 0, the
warp reading the raw DEM (the behaviour before the key).

Which strip filled each cell is recorded in the provenance
(``strip_provenance``: the strips with their dates and cell counts, plus
the per-cell index grid, zlib-compressed).  Heights stay in the source
datum here; the ``geoid_shift`` key (:mod:`elevation_access.geoid_shift`)
reduces them after the fetch.
"""

import base64
import datetime
import os
import zlib

import numpy
import O4_Geo_Utils as GEO

from elevation_access.failures import cap_exceeded_unavailable
from elevation_access.gdal_support import gdal, has_gdal, osr
from elevation_access.registry import register_access_strategy
from elevation_access.stac_assets import _stac_asset_href_to_vsicurl
from elevation_access.strategies.stac import (
    StacCloudOptimizedGeoTiffStrategy,
)
from elevation_access.warp import warp_vsicurl_sources_to_geotiff

__all__ = [
    "NO_STRIP",
    "StacDatedStripsStrategy",
]


#: Index-grid value of a cell no strip filled.
NO_STRIP = -1


_NODATA = -32768.0


#: Bitmask value written where a strip does not reach the cell.
_MASK_OUTSIDE = 255


def strips_newest_first(items, dem_key, mask_key):
    """The items carrying both assets, newest acquisition first (ties by
    id, so the order is deterministic)."""
    usable = [
        item for item in items
        if ((item.get("assets") or {}).get(dem_key) or {}).get("href")
        and ((item.get("assets") or {}).get(mask_key) or {}).get("href")
    ]
    usable.sort(key=lambda item: str(item.get("id")))
    usable.sort(key=_acquired, reverse=True)
    return usable


def _acquired(item):
    """The item's acquisition instant as a sortable UTC string."""
    properties = item.get("properties") or {}
    stamp = properties.get("datetime") or properties.get("start_datetime")
    try:
        parsed = datetime.datetime.fromisoformat(
            str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return ""
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return parsed.isoformat()


def fill_from_strip(composite, strip_index, values, bitmask, number,
                    drop_bits=None):
    """Fill the composite's empty cells from one strip, in place.

    A strip cell is used when its value is valid and its bitmask is 0
    (with ``drop_bits``: carries none of those bits); cells a newer strip
    already filled are never overwritten.  Returns the number of cells
    this strip filled."""
    flagged = (bitmask != 0) if drop_bits is None else (
        (bitmask & drop_bits) != 0)
    usable = (
        (strip_index == NO_STRIP)
        & ~flagged
        & numpy.isfinite(values)
        & (values != _NODATA)
    )
    composite[usable] = values[usable]
    strip_index[usable] = number
    return int(usable.sum())


def encode_strip_index(strip_index):
    """The per-cell strip index as a JSON-safe record."""
    raw = numpy.ascontiguousarray(strip_index, dtype="<i2").tobytes()
    return {
        "rows": int(strip_index.shape[0]),
        "columns": int(strip_index.shape[1]),
        "encoding": "zlib+base64, int16 little-endian, row-major from "
                    "the north-west cell; -1 = no strip",
        "data": base64.b64encode(zlib.compress(raw, 9)).decode("ascii"),
    }


def decode_strip_index(record):
    """The per-cell strip index array of an :func:`encode_strip_index`
    record."""
    raw = zlib.decompress(base64.b64decode(record["data"]))
    return numpy.frombuffer(raw, dtype="<i2").reshape(
        record["rows"], record["columns"]).astype(numpy.int16)


def _warp_bitmask(href, like_dataset):
    """The strip's bitmask on ``like_dataset``'s grid (nearest);
    255 where the strip does not reach."""
    (left, step_x, _rx, top, _ry, step_y) = like_dataset.GetGeoTransform()
    columns = like_dataset.RasterXSize
    rows = like_dataset.RasterYSize
    warped = gdal.Warp(
        "", _stac_asset_href_to_vsicurl(href),
        options=gdal.WarpOptions(
            format="MEM", dstSRS="EPSG:4326", outputType=gdal.GDT_Byte,
            outputBounds=(left, top + rows * step_y,
                          left + columns * step_x, top),
            width=columns, height=rows, resampleAlg="near",
            dstNodata=_MASK_OUTSIDE),
    )
    if warped is None:
        return numpy.full((rows, columns), _MASK_OUTSIDE, dtype=numpy.uint8)
    return warped.GetRasterBand(1).ReadAsArray()


def quality_mask_drop_bits(definition):
    """The ``.elv`` key ``quality_mask_drop_bits`` as an int (``7`` or
    ``1|2|4``), or ``None`` when the definition does not declare it."""
    raw = str(definition.get("quality_mask_drop_bits") or "").strip()
    if not raw:
        return None
    return sum(int(token, 0) for token in raw.split("|") if token.strip())


def drop_flagged_pixels(values, bitmask, drop_bits, nodata):
    """``values`` with every pixel whose bitmask carries a ``drop_bits``
    bit set to ``nodata``, in place; returns the count set."""
    flagged = (bitmask & drop_bits) != 0
    values[flagged] = nodata
    return int(flagged.sum())


def _native_window(dataset, bounding_box_wgs84, margin_px=2):
    """``(x_offset, y_offset, columns, rows)`` of the box (plus a
    bilinear margin) on ``dataset``'s own grid, or ``None`` outside."""
    wgs84 = osr.SpatialReference()
    wgs84.ImportFromEPSG(4326)
    wgs84.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    native = osr.SpatialReference(wkt=dataset.GetProjection())
    native.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    transform = osr.CoordinateTransformation(wgs84, native)
    (west, south, east, north) = bounding_box_wgs84
    corners = [transform.TransformPoint(x, y)[:2] for (x, y) in (
        (west, south), (west, north), (east, south), (east, north),
        ((west + east) / 2.0, south), ((west + east) / 2.0, north))]
    (left, step_x, _rx, top, _ry, step_y) = dataset.GetGeoTransform()
    columns = [(x - left) / step_x for (x, _y) in corners]
    rows = [(y - top) / step_y for (_x, y) in corners]
    x0 = max(int(numpy.floor(min(columns))) - margin_px, 0)
    y0 = max(int(numpy.floor(min(rows))) - margin_px, 0)
    x1 = min(int(numpy.ceil(max(columns))) + margin_px, dataset.RasterXSize)
    y1 = min(int(numpy.ceil(max(rows))) + margin_px, dataset.RasterYSize)
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1 - x0, y1 - y0)


def masked_strip_source(dem_path, mask_path, bounding_box_wgs84, drop_bits,
                        destination):
    """Write the strip DEM's window over the box, on its native grid,
    with the ``drop_bits`` pixels of its bitmask set to nodata, to
    ``destination`` (a ``/vsimem`` GeoTIFF).  Returns ``destination``, or
    ``None`` when the strip does not reach the box."""
    dem = gdal.Open(dem_path)
    window = None if dem is None else _native_window(dem, bounding_box_wgs84)
    if window is None:
        return None
    (x0, y0, columns, rows) = window
    band = dem.GetRasterBand(1)
    nodata = band.GetNoDataValue()
    nodata = _NODATA if nodata is None else nodata
    values = band.ReadAsArray(x0, y0, columns, rows).astype(numpy.float32)
    (left, step_x, rx, top, ry, step_y) = dem.GetGeoTransform()
    geotransform = (left + x0 * step_x, step_x, rx,
                    top + y0 * step_y, ry, step_y)
    bitmask = gdal.Warp(
        "", mask_path, options=gdal.WarpOptions(
            format="MEM", dstSRS=dem.GetProjection(),
            outputType=gdal.GDT_Byte, resampleAlg="near",
            outputBounds=(geotransform[0], geotransform[3] + rows * step_y,
                          geotransform[0] + columns * step_x, geotransform[3]),
            width=columns, height=rows, dstNodata=_MASK_OUTSIDE))
    bitmask = (numpy.full((rows, columns), _MASK_OUTSIDE, numpy.uint8)
               if bitmask is None else bitmask.GetRasterBand(1).ReadAsArray())
    drop_flagged_pixels(values, bitmask, drop_bits, nodata)
    out = gdal.GetDriverByName("GTiff").Create(
        destination, columns, rows, 1, gdal.GDT_Float32)
    out.SetGeoTransform(geotransform)
    out.SetProjection(dem.GetProjection())
    out_band = out.GetRasterBand(1)
    out_band.SetNoDataValue(nodata)
    out_band.WriteArray(values)
    out = None
    return destination


def _strip_warp_source(definition, assets, bounding_box_wgs84, drop_bits,
                       scratch):
    """The path the warp reads for one strip: the raw DEM, or (with
    ``drop_bits``) its quality-masked native window; ``None`` when the
    masked window misses the box."""
    dem = _stac_asset_href_to_vsicurl(
        assets[definition.get("strip_asset_key", "dem")]["href"])
    if drop_bits is None:
        return dem
    return masked_strip_source(
        dem, _stac_asset_href_to_vsicurl(
            assets[definition.get("strip_mask_asset_key", "mask")]["href"]),
        bounding_box_wgs84, drop_bits, scratch)


def _holes_bbox(strip_index, geotransform):
    """The lon/lat box of the still-empty cells, or ``None``."""
    (rows, columns) = numpy.nonzero(strip_index == NO_STRIP)
    if rows.size == 0:
        return None
    (left, step_x, _rx, top, _ry, step_y) = geotransform
    return (left + columns.min() * step_x, top + (rows.max() + 1) * step_y,
            left + (columns.max() + 1) * step_x, top + rows.min() * step_y)


def _item_reaches(item, box):
    """Does the item's footprint bbox meet ``box`` (west,south,east,north)?
    Items without a readable bbox are assumed to."""
    bbox = item.get("bbox")
    if not bbox or len(bbox) < 4:
        return True
    return not (bbox[2] < box[0] or bbox[0] > box[2]
                or bbox[3] < box[1] or bbox[1] > box[3])


@register_access_strategy("stac_dated_strips")
class StacDatedStripsStrategy(StacCloudOptimizedGeoTiffStrategy):
    """Newest-valid-first composite of dated strips (module docstring)."""

    # Coastline band, approach-ring and tile overlay cells too (owner
    # 2026-11-29T19:37Z; docs/specs/coastline-band-providers.md): up to
    # max_strips windowed strip reads over a composite grid of at most
    # MAXIMUM_PIXELS_PER_FETCH; a bigger box (a whole tile at 2 m, ~1.4 G
    # px) answers unavailable and is asked per cell.
    supports_wide_area = True

    _DEFAULT_MAX_STRIPS = 40

    #: A 0.1 degree cell at 1 m at 51 N is ~7,000 x 11,100 px; each strip
    #: read and the composite hold a float32 grid of this size.
    MAXIMUM_PIXELS_PER_FETCH = 100 * 1000 * 1000

    def _search_url_and_body(self, definition, bounding_box_wgs84):
        (url, body, collections, bbox) = super()._search_url_and_body(
            definition, bounding_box_wgs84)
        interval = str(definition.get("search_datetime") or "").strip()
        if interval:
            body["datetime"] = interval
        return (url, body, collections, bbox)

    def fetch(self, definition, bounding_box_wgs84, target_resolution_m,
              destination_path):
        if not has_gdal:
            return None
        self._refuse_oversize(definition, bounding_box_wgs84,
                              target_resolution_m, destination_path)
        items = self.discover(definition, bounding_box_wgs84)
        if not items:
            return None
        dem_key = definition.get("strip_asset_key", "dem")
        mask_key = definition.get("strip_mask_asset_key", "mask")
        strips = strips_newest_first(items, dem_key, mask_key)
        max_strips = int(float(definition.get(
            "max_strips", self._DEFAULT_MAX_STRIPS)))
        state = self._composite(definition, strips[:max_strips],
                                bounding_box_wgs84, target_resolution_m,
                                destination_path)
        if state is None:
            return None
        return self._record(definition, items, state, bounding_box_wgs84,
                            target_resolution_m)

    def _refuse_oversize(self, definition, bounding_box_wgs84,
                         target_resolution_m, destination_path=None):
        """THE CAP CLASS: a composite grid past ``max_pixels_per_fetch``
        answers unavailable before the search -- never a no-coverage."""
        (west, south, east, north) = bounding_box_wgs84
        pixel_m = max(float(target_resolution_m or 0.0), 0.1)
        width = (east - west) * GEO.lon_to_m((south + north) / 2.0) / pixel_m
        height = (north - south) * GEO.lat_to_m / pixel_m
        maximum = int(float(definition.get(
            "max_pixels_per_fetch", self.MAXIMUM_PIXELS_PER_FETCH)))
        if width * height > maximum:
            raise cap_exceeded_unavailable(
                definition, "%d x %d px" % (width, height),
                "%d px" % maximum, "max_pixels_per_fetch", destination_path)

    def _composite(self, definition, strips, bounding_box_wgs84,
                   target_resolution_m, destination_path):
        """Read strips newest first into ``destination_path``; the
        composite state, or ``None`` when no strip gave a cell."""
        scratch = destination_path + ".strip.tif"
        masked = "/vsimem/%s.masked.tif" % os.path.basename(destination_path)
        drop_bits = quality_mask_drop_bits(definition)
        composite = strip_index = dataset = None
        used = []
        try:
            for strip in strips:
                if strip_index is not None:
                    holes = _holes_bbox(strip_index,
                                        dataset.GetGeoTransform())
                    if holes is None:
                        break
                    if not _item_reaches(strip, holes):
                        continue
                assets = strip["assets"]
                source = _strip_warp_source(definition, assets,
                                            bounding_box_wgs84, drop_bits,
                                            masked)
                if source is None or not warp_vsicurl_sources_to_geotiff(
                        [source], bounding_box_wgs84, target_resolution_m, scratch,
                        value_floor_m=float(definition.get(
                            "value_floor_m", -600.0)),
                        provider_code=definition.get("code")):
                    continue
                strip_dataset = gdal.Open(scratch)
                values = strip_dataset.GetRasterBand(1).ReadAsArray()
                if composite is None:
                    dataset = gdal.GetDriverByName("MEM").CreateCopy(
                        "", strip_dataset)
                    composite = numpy.full(values.shape, _NODATA,
                                           dtype=numpy.float32)
                    strip_index = numpy.full(values.shape, NO_STRIP,
                                             dtype=numpy.int16)
                bitmask = _warp_bitmask(assets[definition.get(
                    "strip_mask_asset_key", "mask")]["href"], strip_dataset)
                strip_dataset = None
                filled = fill_from_strip(composite, strip_index, values,
                                         bitmask, len(used), drop_bits)
                used.append((strip, filled))
        finally:
            if os.path.exists(scratch):
                os.remove(scratch)
            if gdal.VSIStatL(masked) is not None:
                gdal.Unlink(masked)
        if composite is None or not (strip_index != NO_STRIP).any():
            return None
        band = dataset.GetRasterBand(1)
        band.WriteArray(composite)
        band.SetNoDataValue(_NODATA)
        gdal.GetDriverByName("GTiff").CreateCopy(
            destination_path, dataset,
            options=["COMPRESS=DEFLATE", "PREDICTOR=3", "TILED=YES"])
        return {"used": used, "strip_index": strip_index,
                "geotransform": list(dataset.GetGeoTransform())}

    @staticmethod
    def _record(definition, items, state, bounding_box_wgs84,
                target_resolution_m):
        strip_index = state["strip_index"]
        cells = int(strip_index.size)
        strips = [{
            "number": number,
            "id": strip.get("id"),
            "acquired": (strip.get("properties") or {}).get("datetime"),
            "cells_filled": filled,
        } for (number, (strip, filled)) in enumerate(state["used"])]
        index_record = encode_strip_index(strip_index)
        index_record["geotransform"] = state["geotransform"]
        return {
            "provider": definition.get("code"),
            "access_strategy": definition.get("access_strategy"),
            "source_ids": [strip["id"] for strip in strips
                           if strip["cells_filled"]],
            "collections": [
                token.strip() for token in
                str(definition.get("collections", "")).split(",")
                if token.strip()],
            "native_resolution_m": definition.get("native_resolution_m"),
            "license": definition.get("license"),
            "attribution": definition.get("attribution"),
            "vertical_datum": definition.get("vertical_datum"),
            "strip_provenance": {
                "order": "newest acquisition first; a cell takes the "
                         "newest strip whose bitmask is 0 there",
                "strips_listed": len(items),
                "strips": strips,
                "covered_fraction": round(
                    float((strip_index != NO_STRIP).sum()) / cells, 6),
                "index_grid": index_record,
            },
            "fetch_date": datetime.date.today().isoformat(),
            "bounding_box_wgs84": list(bounding_box_wgs84),
            "resolution_m": target_resolution_m,
        }
