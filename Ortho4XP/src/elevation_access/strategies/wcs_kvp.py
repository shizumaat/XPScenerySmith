"""GetCoverage by explicit key-value URL for quirky WCS servers.

The ``wcs_kvp`` access strategy (:class:`WcsKvpStrategy`).

Everything used by this strategy alone lives in this file; what it
shares with other strategies is imported from ``elevation_access``.
"""

import datetime
import os

import numpy
import O4_Geo_Utils as GEO
import O4_UI_Utils as UI

from elevation_access.base import ProviderUnavailable
from elevation_access.definitions import (
    _bounding_boxes_intersect,
    _coverage_bbox_intersects,
    _parse_bounding_box,
    _parse_float,
    export_image_definition_refusal,
    transform_bounding_box_to_epsg,
)
from elevation_access.failures import cap_exceeded_unavailable
from elevation_access.gdal_support import gdal, has_gdal
from elevation_access.needed_area import box_needed
from elevation_access.registry import register_access_strategy
from elevation_access.vertical_units import _raster_vertical_unit
from elevation_access.warp import (
    _geotiff_has_valid_data,
    warp_vsicurl_sources_to_geotiff,
)

__all__ = [
    "WcsKvpStrategy",
]


def _metres_per_unit(source_epsg, bounding_box_wgs84):
    """Ground metres per ``source_epsg`` unit along x and y.

    A projected CRS is in metres (1, 1).  A GEOGRAPHIC request
    (``source_epsg=4326``: IGN's overseas RGE ALTI, whose territories
    span five UTM zones and no common projected CRS) is in degrees, so
    the pad and the pixel grid convert at the box's centre latitude --
    otherwise ``PAD_M`` would pad 60 DEGREES and a 1 m pixel would be a
    degree wide.  The template orders the axes itself (WMS 1.3.0 wants
    ``BBOX={ymin},{xmin},{ymax},{xmax}`` in EPSG:4326).
    """
    if source_epsg != 4326:
        return (1.0, 1.0)
    (_west, south, _east, north) = bounding_box_wgs84
    return (GEO.lon_to_m((south + north) / 2.0), GEO.lat_to_m)


def _wms_layer(definition, bounding_box_wgs84):
    """The layer a ``{layer}`` template asks for over this box, or ``None``.

    A server may keep one dataset as several native pyramids: IGN serves
    RGE ALTI 1 m as one Lambert-93 / UTM pyramid per territory, while its
    single all-France layer is a WGS84G pyramid whose finest level is
    ~4.4e-5 degree (~4.8 m N-S; a 1 m request comes back as 5x5 px
    blocks, measured 2026-11-25).  Each ``wms_layer=LAYER W,S,E,N`` line
    names one pyramid and its box; the first whose box meets the request
    wins.  A template without ``{layer}`` needs none (empty string).
    """
    if "{layer}" not in definition.get("wcs_getcoverage_template", ""):
        return ""
    for entry in str(definition.get("wms_layer", "")).split(";"):
        (name, _, box_text) = entry.strip().partition(" ")
        box = _parse_bounding_box(box_text.strip())
        if name and box and _bounding_boxes_intersect(box, bounding_box_wgs84):
            return name
    return None


# =====================================================================
# Strategy 10: wcs_kvp (hand-built GetCoverage for non-standard WCS)
# =====================================================================
@register_access_strategy("wcs_kvp")
class WcsKvpStrategy:
    """GetCoverage by explicit key-value URL for quirky WCS servers.

    Some INSPIRE deployments defeat GDAL's WCS driver (Hesse's
    advertises octet-stream as its native format and the driver's
    negotiation returns empty rasters), yet answer a plain KVP
    GetCoverage perfectly.  The definition spells the WHOLE request
    out as ``wcs_getcoverage_template`` with ``{xmin}/{ymin}/{xmax}/
    {ymax}`` placeholders in ``source_epsg`` coordinates; fetch pads
    the airport box, downloads the returned GeoTIFF and warps it
    through the shared core.
    """

    # Coastline band, approach-ring and tile overlay cells too (owner
    # 2026-11-29T19:36Z; docs/specs/coastline-band-providers.md): the server
    # renders the asked window; a box over MAXIMUM_PIXELS_PER_FETCH (a
    # whole tile at 1 m) answers unavailable.
    supports_wide_area = True

    PAD_M = 60.0
    #: A 0.1 degree cell at 0.5 m on the equator is ~22,300 x 22,300 px
    #: (with the pad); a whole tile at 1 m (~111,000 x 80,000) is past it.
    MAXIMUM_PIXELS_PER_FETCH = 600 * 1000 * 1000

    def _request_url(self, definition, bounding_box_wgs84,
                     target_resolution_m=None):
        """The first (for an untiled definition, the only) request."""
        return self._request_urls(definition, bounding_box_wgs84,
                                  target_resolution_m)[0]

    def _request_grid(self, definition, bounding_box_wgs84,
                      target_resolution_m=None):
        """The padded box in ``source_epsg`` units, the request pixel
        (metres) and the whole request's width and height in pixels."""
        source_epsg = int(float(definition.get("source_epsg", 25832)))
        (x_min, y_min, x_max, y_max) = transform_bounding_box_to_epsg(
            bounding_box_wgs84, source_epsg
        )
        (metres_x, metres_y) = _metres_per_unit(source_epsg,
                                                bounding_box_wgs84)
        (pad_x, pad_y) = (self.PAD_M / metres_x, self.PAD_M / metres_y)
        x_min, y_min = x_min - pad_x, y_min - pad_y
        x_max, y_max = x_max + pad_x, y_max + pad_y
        native = _parse_float(
            definition.get("native_resolution_m"), 1.0
        )
        # Never ask for finer pixels than the inset target: the fetch
        # core warps down to the target anyway, so requesting native
        # only inflates the server render and the transfer (the same
        # over-fetch the FRANCE50CM tiles had — measured ~6x slower).
        pixel_m = native
        target = _parse_float(target_resolution_m, 0.0)
        if target and target > native:
            pixel_m = target
        width = max(1, int(round((x_max - x_min) * metres_x / pixel_m)))
        height = max(1, int(round((y_max - y_min) * metres_y / pixel_m)))
        return (x_min, y_min, x_max, y_max, pixel_m, width, height)

    def _request_urls(self, definition, bounding_box_wgs84,
                      target_resolution_m=None):
        """The padded box as one request, or -- when the definition
        declares the server's ``max_request_pixels`` -- as a grid of
        requests each within that size at the requested pixel (#1217:
        a WMS GetMap above MaxWidth is refused, and capping one request
        would silently coarsen a large airport's inset), keeping only the
        windows that meet the caller's needed area
        (:mod:`elevation_access.needed_area`).  No request
        (``[]``) when a ``{layer}`` template has no layer for the box."""
        layer = _wms_layer(definition, bounding_box_wgs84)
        if layer is None:
            return []
        (x_min, y_min, x_max, y_max, pixel_m, width, height) = \
            self._request_grid(definition, bounding_box_wgs84,
                               target_resolution_m)
        source_epsg = int(float(definition.get("source_epsg", 25832)))
        (metres_x, metres_y) = _metres_per_unit(source_epsg,
                                                bounding_box_wgs84)
        digits = 7 if source_epsg == 4326 else 2
        declared = _parse_float(definition.get("max_request_pixels"), 0.0)
        if not declared:
            if not box_needed((x_min, y_min, x_max, y_max), source_epsg):
                return []
            # Legacy single request: ArcGIS exportImage caps at 8000 px.
            return [self._fill(definition, (x_min, y_min, x_max, y_max),
                               min(width, 8000), min(height, 8000), digits,
                               layer)]
        limit = int(declared)
        columns = -(-width // limit)
        rows = -(-height // limit)
        urls = []
        for row in range(rows):
            for column in range(columns):
                pixels_x = min(limit, width - column * limit)
                pixels_y = min(limit, height - row * limit)
                step_x = pixel_m / metres_x
                step_y = pixel_m / metres_y
                left = x_min + column * limit * step_x
                bottom = y_min + row * limit * step_y
                window = (left, bottom, left + pixels_x * step_x,
                          bottom + pixels_y * step_y)
                # #2335: a window outside the caller's needed area (a
                # band cell's open sea) is not asked; it warps as nodata.
                if not box_needed(window, source_epsg):
                    continue
                urls.append(self._fill(
                    definition, window, pixels_x, pixels_y, digits, layer))
        return urls

    @staticmethod
    def _fill(definition, box, width, height, digits=2, layer=""):
        (x_min, y_min, x_max, y_max) = box
        return (
            definition["wcs_getcoverage_template"]
            .replace("{xmin}", repr(round(x_min, digits)))
            .replace("{ymin}", repr(round(y_min, digits)))
            .replace("{xmax}", repr(round(x_max, digits)))
            .replace("{ymax}", repr(round(y_max, digits)))
            # ArcGIS exportImage / WMS GetMap want an explicit pixel size.
            .replace("{width}", str(width))
            .replace("{height}", str(height))
            .replace("{layer}", layer)
            # #155: an ArcGIS exportImage template sends noData={nodata},
            # filled from the definition's own nodata key -- never empty.
            .replace("{nodata}", str(definition.get("nodata", "")).strip())
        )

    def discover(self, definition, bounding_box_wgs84):
        if not _coverage_bbox_intersects(definition, bounding_box_wgs84):
            return None
        urls = self._request_urls(definition, bounding_box_wgs84)
        return [{"url": url} for url in urls] or None

    def fetch(
        self,
        definition,
        bounding_box_wgs84,
        target_resolution_m,
        destination_path,
    ):
        if not has_gdal:
            return None
        if not _coverage_bbox_intersects(definition, bounding_box_wgs84):
            return None
        refusal = export_image_definition_refusal(definition)
        if refusal:
            raise ProviderUnavailable(refusal)
        self._refuse_oversize(definition, bounding_box_wgs84,
                              target_resolution_m, destination_path)
        urls = self._request_urls(definition, bounding_box_wgs84,
                                  target_resolution_m=target_resolution_m)
        if not urls:
            return None
        os.makedirs(os.path.dirname(destination_path), exist_ok=True)
        scratch_paths = []
        try:
            for index, url in enumerate(urls):
                scratch_path = "%s.getcoverage%d.tif" % (
                    destination_path, index)
                if not self._download(definition, url, scratch_path):
                    return None
                scratch_paths.append(scratch_path)
            return self._warp(definition, bounding_box_wgs84,
                              target_resolution_m, destination_path,
                              scratch_paths, urls)
        finally:
            for scratch_path in scratch_paths:
                try:
                    os.remove(scratch_path)
                except OSError:
                    pass

    def _refuse_oversize(self, definition, bounding_box_wgs84,
                         target_resolution_m, destination_path=None):
        """THE CAP CLASS: a box whose request grid passes
        ``max_pixels_per_fetch`` (a whole tile at 1 m) answers unavailable
        before any request -- never a no-coverage."""
        (_x0, _y0, _x1, _y1, _pixel, width, height) = self._request_grid(
            definition, bounding_box_wgs84, target_resolution_m)
        maximum = int(float(definition.get(
            "max_pixels_per_fetch", self.MAXIMUM_PIXELS_PER_FETCH)))
        if width * height > maximum:
            raise cap_exceeded_unavailable(
                definition, "%d x %d px" % (width, height),
                "%d px" % maximum, "max_pixels_per_fetch", destination_path)

    @staticmethod
    def _download(definition, url, scratch_path):
        """One GeoTIFF answer written to ``scratch_path``, or ``None``."""
        import requests

        try:
            response = requests.get(url, timeout=300)
            if response.status_code != 200 or not response.content[
                :4
            ].startswith((b"II*\x00", b"MM\x00*")):
                return None
            with open(scratch_path, "wb") as handle:
                handle.write(response.content)
        except Exception as error:
            UI.vprint(
                1, "   WARNING: WCS GetCoverage failed:", str(error)
            )
            return None
        if "exportimage" in url.lower():
            # #155: an exportImage answer must carry the declared nodata
            # TAG; an untagged body reads 0.0 (false sea level) where the
            # service has no data.  Refused before it can be warped.
            try:
                dataset = gdal.Open(scratch_path)
                band = dataset.GetRasterBand(1) if dataset else None
                tag = band.GetNoDataValue() if band is not None else None
                dataset = None
            except Exception:
                tag = None
            declared = _parse_float(definition.get("nodata"), None)
            if tag is None or declared is None or not numpy.isclose(
                    float(tag), float(declared)):
                try:
                    os.remove(scratch_path)
                except OSError:
                    pass
                raise ProviderUnavailable(
                    "%s: exportImage answer carries nodata tag %r, declared "
                    "%r - refused (an untagged answer reads 0.0 where the "
                    "service has no data, #155)"
                    % (definition.get("code"), tag, declared))
        return True

    @staticmethod
    def _warp(definition, bounding_box_wgs84, target_resolution_m,
              destination_path, scratch_paths, urls):
        # A server that tags no nodata (SIGSC's GeoServer reads 0.0 over
        # sea and voids) declares its fill as ``source_nodata``, the key
        # the other strategies already read, so the warp masks it before
        # resampling instead of blending a false sea level into the coast.
        warped = warp_vsicurl_sources_to_geotiff(
            scratch_paths,
            bounding_box_wgs84,
            target_resolution_m,
            destination_path,
            source_nodata=_parse_float(definition.get("source_nodata")),
            value_floor_m=float(definition.get("value_floor_m", -600.0)),
            vertical_unit=_raster_vertical_unit(definition),
            provider_code=definition.get("code"),
        )
        if not warped:
            return None
        if not _geotiff_has_valid_data(destination_path):
            try:
                os.remove(destination_path)
            except OSError:
                pass
            return None
        return {
            "provider": definition.get("code"),
            "access_strategy": definition.get("access_strategy"),
            "source_urls": list(urls),
            "native_resolution_m": definition.get("native_resolution_m"),
            "license": definition.get("license"),
            "attribution": definition.get("attribution"),
            "vertical_datum": definition.get("vertical_datum"),
            "datum_note": (
                "Elevations are in the source vertical datum; lidar is "
                "treated as truth and is NOT shifted toward the base DEM."
            ),
            "fetch_date": datetime.date.today().isoformat(),
            "bounding_box_wgs84": list(bounding_box_wgs84),
            "resolution_m": target_resolution_m,
        }
