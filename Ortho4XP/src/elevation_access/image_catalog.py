"""An ArcGIS ImageServer's catalog, standing in for a listing that is down.

A mosaic ImageServer publishes its catalog: one item per source raster,
with the raster's own download URL.  When the product listing of a
provider is in an outage (#2325: the USGS TNM search answers 504 while
its rasters on S3 are fine), the catalog names the SAME rasters, and the
strategy reads them as it always does -- so nothing is resampled by the
server, and nothing is filled from its coarser layers (an ``exportImage``
answer silently is).

The catalog is an answer about what it LISTS, never about coverage: an
empty, truncated or unusable catalog answer returns ``None`` and the
listing's own outage stands.
"""

from __future__ import annotations

import re

__all__ = ["catalog_sources"]

#: An item belongs to the product asked for when its cell size is within
#: these factors of the product's native resolution (1 m: 0.75-1.5 m; the
#: 1/3 arc-second layer reads 10.3 m, the Alaska 5 m model neither).
_CELL_SIZE_FACTORS = (0.75, 1.5)

#: The grid cell in a 3DEP product's title and file name.
_GRID_CELL = re.compile(r"x\d+y\d+")


def _download_url(record, siblings):
    """The raster's URL.  A few records carry another field there; the
    same product's neighbouring cell then names it (same title and URL
    but for the grid cell), else ``None``."""
    url = str(record.get("URL") or "").strip()
    if url.startswith("http"):
        return url
    title = str(record.get("title") or "")
    cell = _GRID_CELL.search(title)
    if cell is None:
        return None
    for other in siblings:
        other_url = str(other.get("URL") or "").strip()
        other_title = str(other.get("title") or "")
        other_cell = _GRID_CELL.search(other_title)
        if (other_cell is not None and other_url.startswith("http")
                and other_cell.group(0) in other_url
                and _GRID_CELL.sub("", other_title)
                == _GRID_CELL.sub("", title)):
            return other_url.replace(other_cell.group(0), cell.group(0))
    return None


def _publication_date(value):
    """``20250611`` as ``2025-06-11`` (a bare year stays one)."""
    text = str(value or "")
    if len(text) == 8 and text.isdigit():
        return "%s-%s-%s" % (text[:4], text[4:6], text[6:])
    return text


def catalog_sources(definition, bounding_box_wgs84, timeout=60):
    """The definition's products over the box as its ``catalog_query_url``
    lists them (the ``tnm_cog`` source records), or ``None`` when the
    catalog gives no complete, usable list.  An unreachable catalog
    raises transient."""
    from urllib.parse import urlencode

    import requests

    from elevation_access.definitions import _parse_float
    from elevation_access.discovery import (
        discovery_json_payload,
        raise_transient_discovery_failure,
    )

    native = _parse_float(definition.get("native_resolution_m"), 0.0)
    if not native:
        return None
    query_url = str(definition["catalog_query_url"]).strip()
    description = "%s image catalog" % definition.get("code")
    url = query_url + "?" + urlencode({
        "where": "Category = 1 AND LowPS >= %g AND LowPS <= %g" % tuple(
            factor * native for factor in _CELL_SIZE_FACTORS),
        "geometry": "%r,%r,%r,%r" % tuple(
            float(value) for value in bounding_box_wgs84),
        "geometryType": "esriGeometryEnvelope",
        "inSR": "4326",
        "spatialRel": "esriSpatialRelIntersects",
        "outFields": "URL,title,pubdate",
        "returnGeometry": "false",
        "f": "json",
    })
    try:
        response = requests.get(url, timeout=timeout)
    except Exception as error:
        raise_transient_discovery_failure(description + " request", error)
    payload = discovery_json_payload(response, description)
    features = payload.get("features") if isinstance(payload, dict) else None
    if not isinstance(features, list) or payload.get("error") or payload.get(
            "exceededTransferLimit"):
        return None
    records = [feature.get("attributes") or {} for feature in features]
    sources = []
    for record in records:
        download_url = _download_url(record, records)
        if download_url is None:
            return None     # a newer raster is missing from the list
        sources.append({
            "download_url": download_url,
            "source_id": download_url.rsplit("/", 1)[-1],
            "title": record.get("title"),
            "publication_date": _publication_date(record.get("pubdate")),
            "listed_by": query_url,
        })
    return sources or None
