"""INEGI (Mexico) 1:10 000 elevation sheets, listed and downloaded by POST.

The ``inegi_sheets`` access strategy (:class:`InegiSheetsStrategy`).

Everything used by this strategy alone lives in this file; what it
shares with other strategies is imported from ``elevation_access``.
"""

import datetime
import json
import math
import os

import O4_UI_Utils as UI

from elevation_access import fetch_scratch
from elevation_access.base import TransientFetchError
from elevation_access.definitions import (
    _bounding_boxes_intersect,
    _coverage_bbox_intersects,
    _parse_float,
    provider_cache_path,
)
from elevation_access.discovery import (
    discovery_json_payload,
    raise_transient_discovery_failure,
)
from elevation_access.downloads import (
    _write_refused_by_armed_guard,
    archive_raster_members,
    download_zip_whole,
)
from elevation_access.failures import cap_exceeded_unavailable
from elevation_access.gdal_support import has_gdal
from elevation_access.registry import register_access_strategy
from elevation_access.vertical_units import _raster_vertical_unit
from elevation_access.warp import (
    _geotiff_has_valid_data,
    warp_vsicurl_sources_to_geotiff,
)

__all__ = [
    "InegiSheetsStrategy",
]

_EARTH_RADIUS_M = 6378137.0


def _sheet_box_from_centroid(x_3857, y_3857, width_deg, height_deg, pad_deg):
    """``[west, south, east, north]`` (EPSG:4326) of the sheet whose Web
    Mercator centroid the listing gives: the centroid +- half the sheet's
    fixed size in degrees (the 1:10 000 grid is 1/18 x 1/16 degree), padded
    by ``pad_deg`` for the overlap band ("faja de excedencia") every sheet
    carries past its nominal edge."""
    lon = math.degrees(x_3857 / _EARTH_RADIUS_M)
    lat = math.degrees(
        2.0 * math.atan(math.exp(y_3857 / _EARTH_RADIUS_M)) - math.pi / 2.0)
    half_w = width_deg / 2.0 + pad_deg
    half_h = height_deg / 2.0 + pad_deg
    return [lon - half_w, lat - half_h, lon + half_w, lat + half_h]


def _post_json(url, form, description):
    """One anonymous form POST answered with JSON (transient on outage)."""
    import requests

    try:
        response = requests.post(
            url, data=form, timeout=(30, 120),
            headers={"Content-Type": "application/x-www-form-urlencoded"})
    except Exception as error:
        raise_transient_discovery_failure(description, error)
    return discovery_json_payload(response, description)


@register_access_strategy("inegi_sheets")
class InegiSheetsStrategy:
    """INEGI's 1:10 000 terrain sheets (5 m and 1.5 m).

    The Elevaciones de Mexico viewer is a front end over plain HTTP
    endpoints (probe 2026-11-29, ``docs/elevation_sources_research.md``):

    * ``sheet_list_url`` POSTed with ``sheet_list_form`` (``res=5&mod=T``)
      lists EVERY sheet of the product as ``{cve, x, y}`` -- the sheet key
      and its centroid in EPSG:3857.  Fetched ONCE per install and kept as
      ``<code>_sheet_index.json`` beside the other listing caches.
    * ``sheet_detail_url`` POSTed with the same form plus ``cve=<key>``
      answers ``url_descarga`` and ``archivo``
      (``|_b.zip,4.63 MB|...``); the BIL archive is ``url_descarga`` +
      ``archive_suffix``, a static download.  Memoised per sheet.

    The archive (backslash member paths, read fine through ``/vsizip/``)
    holds one float32 EHdr ``.bil`` in its UTM zone (ITRF2008) with an
    exact float32 nodata, warped through the shared core.
    """

    MAXIMUM_SHEETS_PER_FETCH = 24
    # Coastline band and tile overlay cells too (owner 2026-11-29T19:24Z:
    # MMPR's 40 band cells had no source finer than 30 m).  A band cell
    # (1/9 degree) touches a handful of sheets; a box over the sheet cap
    # (a whole-tile overlay) answers unavailable and the ladder moves on.
    supports_wide_area = True

    def index_path(self, definition):
        return provider_cache_path(definition, "_sheet_index.json")

    def _load_index(self, definition):
        try:
            with open(self.index_path(definition), "r",
                      encoding="utf-8") as handle:
                index = json.load(handle)
            return index if isinstance(index, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_index(self, definition, index):
        """Atomic write, never under an armed harness guard that refuses
        it (the ``coordinate_named_url_list`` index idiom, #1544)."""
        index_file = self.index_path(definition)
        if _write_refused_by_armed_guard(index_file):
            return
        scratch = "%s.tmp-%d" % (index_file, os.getpid())
        try:
            os.makedirs(os.path.dirname(index_file), exist_ok=True)
            with open(scratch, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(index, handle)
            os.replace(scratch, index_file)
        except OSError as error:
            if os.path.exists(scratch):
                os.remove(scratch)
            UI.vprint(1, "   WARNING: sheet index not cached (%s) - used "
                      "from memory" % error)

    def _sheets(self, definition, index):
        """``{cve: box}`` for every sheet of the product (memoised)."""
        if isinstance(index.get("sheets"), dict):
            return index["sheets"]
        payload = _post_json(definition["sheet_list_url"],
                             definition["sheet_list_form"],
                             "INEGI sheet listing")
        if not isinstance(payload, list):
            return {}
        width = _parse_float(definition.get("sheet_width_deg"), 1.0 / 18.0)
        height = _parse_float(definition.get("sheet_height_deg"), 1.0 / 16.0)
        pad = _parse_float(definition.get("sheet_edge_pad_deg"), 0.002)
        sheets = {}
        for entry in payload:
            try:
                box = _sheet_box_from_centroid(
                    float(entry["x"]), float(entry["y"]), width, height, pad)
            except (KeyError, TypeError, ValueError):
                continue
            sheets[str(entry["cve"])] = [round(value, 6) for value in box]
        UI.vprint(1, "    Indexing the", definition.get("code"),
                  "sheet list (", len(sheets), "sheets, once per install).")
        index["sheets"] = sheets
        index["archives"] = {}
        self._save_index(definition, index)
        return sheets

    def discover(self, definition, bounding_box_wgs84):
        if not _coverage_bbox_intersects(definition, bounding_box_wgs84):
            return None
        index = self._load_index(definition)
        sheets = self._sheets(definition, index)
        found = [
            {"source_id": cve, "bbox": box}
            for (cve, box) in sorted(sheets.items())
            if _bounding_boxes_intersect(box, bounding_box_wgs84)
        ]
        return found or None

    def _archive_url(self, definition, index, cve):
        """The BIL archive of one sheet, or ``None`` when the product holds
        no such archive for it."""
        archives = index.setdefault("archives", {})
        if archives.get(cve):
            return archives[cve]
        form = "%s&cve=%s" % (definition["sheet_list_form"], cve)
        payload = _post_json(definition["sheet_detail_url"], form,
                             "INEGI sheet %s download query" % cve)
        suffix = definition.get("archive_suffix", "_b.zip")
        for record in payload if isinstance(payload, list) else ():
            base = str((record or {}).get("url_descarga") or "")
            offered = str((record or {}).get("archivo") or "")
            if base and ("|%s," % suffix) in offered:
                archives[cve] = base + suffix
                self._save_index(definition, index)
                return archives[cve]
        return None

    def _sheet_members(self, definition, index, source, destination_path,
                       scratch_paths):
        """``(url, [/vsizip/ .bil paths])`` of one downloaded sheet, or
        ``None`` when the product offers no archive for it (a 404 too)."""
        url = self._archive_url(definition, index, source["source_id"])
        if not url:
            return None
        scratch = fetch_scratch.scratch_destination(
            "%s.%s.zip" % (destination_path, source["source_id"]))
        scratch_paths.append(scratch)
        if not download_zip_whole(
                definition, dict(source, download_url=url), scratch, None,
                "%s sheet %s" % (definition.get("code"),
                                 source["source_id"])):
            return None
        members = list(archive_raster_members("/vsizip/" + scratch,
                                              (".bil",)))
        if not members:
            raise TransientFetchError(
                "%s: sheet %s archive holds no .bil member"
                % (definition.get("code"), source["source_id"]))
        return (url, members)

    def fetch(
        self,
        definition,
        bounding_box_wgs84,
        target_resolution_m,
        destination_path,
    ):
        if not has_gdal:
            return None
        sources = self.discover(definition, bounding_box_wgs84)
        if not sources:
            return None
        cap = int(_parse_float(definition.get("max_sheets_per_airport"),
                               self.MAXIMUM_SHEETS_PER_FETCH))
        if len(sources) > cap:
            raise cap_exceeded_unavailable(
                definition, "%d sheets" % len(sources), "%d sheets" % cap,
                "max_sheets_per_airport", destination_path)
        index = self._load_index(definition)
        scratch_paths = []
        members = []
        urls = []
        warped = False
        try:
            for source in sources:
                sheet = self._sheet_members(definition, index, source,
                                            destination_path, scratch_paths)
                if sheet is not None:
                    urls.append(sheet[0])
                    members.extend(sheet[1])
            if members:
                os.makedirs(os.path.dirname(destination_path), exist_ok=True)
                warped = warp_vsicurl_sources_to_geotiff(
                    members,
                    bounding_box_wgs84,
                    target_resolution_m,
                    destination_path,
                    value_floor_m=float(
                        definition.get("value_floor_m", -600.0)),
                    vertical_unit=_raster_vertical_unit(definition),
                    provider_code=definition.get("code"),
                    # The EHdr driver finds its .hdr / .prj through the
                    # sibling listing that the engine-wide EMPTY_DIR
                    # policy (remote reads) hands it empty: these are
                    # LOCAL archive members, so list them.
                    gdal_configuration_options={
                        "GDAL_DISABLE_READDIR_ON_OPEN": "FALSE"},
                )
        finally:
            for scratch in scratch_paths:
                fetch_scratch.discard(scratch)
        if not warped or not _geotiff_has_valid_data(destination_path):
            if os.path.isfile(destination_path):
                os.remove(destination_path)
            return None
        return {
            "provider": definition.get("code"),
            "access_strategy": definition.get("access_strategy"),
            "source_urls": urls,
            "source_ids": [source["source_id"] for source in sources],
            "native_resolution_m": definition.get("native_resolution_m"),
            "license": definition.get("license"),
            "attribution": definition.get("attribution"),
            "vertical_datum": definition.get("vertical_datum"),
            "datum_note": (
                "Elevations are in the source vertical datum; the sheets "
                "are treated as truth and NOT shifted toward the base DEM."
            ),
            "fetch_date": datetime.date.today().isoformat(),
            "bounding_box_wgs84": list(bounding_box_wgs84),
            "resolution_m": target_resolution_m,
        }
