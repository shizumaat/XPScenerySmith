"""One graded elevation cell, fetched once and only where it is missing.

The coastline band, the approach rings and the tile overlay fetch their
0.1 degree cells through :func:`obtain_cell` (#2258, RULINGS 2026-11-30e):

* ONE FLIGHT per cell raster across threads and processes
  (``O4_Download_Manager.fetch``), installed by one rename.  Who waited
  takes the leader's raster, its no-coverage answer or its failure, and
  never asks again; a stopped or killed leader is taken over.  A recorded
  no-coverage of a flight that just ended answers a later asker too.
* THE AREA A CELL HOLDS.  A band cell is fetched for its shore strip
  (:mod:`elevation_access.needed_area`); the strip is recorded IN the
  raster (:data:`AREA_ITEM`), so a held cell is accepted only where it
  covers the need (:func:`missing_area`) and otherwise only the missing
  part is fetched and merged.  A raster with no record holds its whole
  cell (a fetch no strip limited, and every cell older than the record).
* A FINER HELD CELL of the same provider and rung answers a coarser one
  by a local warp (:func:`finer_held`), with no request.
* TOO LITTLE DATA IS NO DATA, however the cell was obtained (#2315, #2351):
  fetched, cut from a finer held cell or copied from another cache, a cell
  that is ``sparse`` is never installed, and a near-empty held cell is not
  a held one; that it covers the need is the provider's recorded answer.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import time

import O4_Download_Manager as DOWNLOADS
import O4_File_Names as FNAMES
import O4_UI_Utils as UI

from elevation_access import fetch_scratch, native_store
from elevation_access.base import TransientFetchError
from elevation_access.downloads import _write_refused_by_armed_guard
from elevation_access.gdal_support import gdal, has_gdal
from elevation_access.needed_area import needing
from elevation_access.provider_fill import carry_base_witness
from elevation_access.warp import warp_vsicurl_sources_to_geotiff

__all__ = ["AREA_ITEM", "CONSTANT", "NO_DATA", "OK", "RAISED", "finer_held",
           "is_partial", "missing_area", "obtain_cell"]

#: :func:`obtain_cell`'s outcomes (``NO_DATA``: no usable coverage).
OK = "ok"
NO_DATA = "no-data"
CONSTANT = "constant"
RAISED = "raised"

#: The raster metadata item naming the area it was fetched for (WKT).
AREA_ITEM = "O4_NEEDED_AREA"
#: A sliver narrower than this is no missing area (about 11 m).
AREA_SLACK_DEG = 1e-4
#: How long a flight's no-coverage answers those who come after it (the
#: caller's own stamp is durable but written at the end of its pass).
NEGATIVE_S = 600.0

_CELL_NAME = re.compile(r"^(cell_\d\d_\d\d_.+_)([0-9.]+)m\.tif$")
_CELL_FOLDERS = ("_coastline_band", FNAMES.APPROACH_RING_DIR_SUFFIX,
                 "_tile_overlay")


def _held_area(path):
    """The area recorded in a held raster; ``None``: the whole cell."""
    if not has_gdal:
        return None
    try:
        dataset = gdal.Open(path)
        text = dataset.GetMetadataItem(AREA_ITEM)
        if not text:
            return None
        from shapely import from_wkt

        return from_wkt(text)
    except Exception:
        return None


def is_partial(path):
    """Does the held raster record an area (a shore strip) as its extent?"""
    return _held_area(path) is not None


def missing_area(path, needed, box):
    """What the held raster ``path`` lacks of ``needed`` (``None``: the
    whole ``box``), or ``None`` when it covers it."""
    held = _held_area(path)
    if held is None:
        return None
    if needed is None:
        from shapely.geometry import box as shapely_box

        needed = shapely_box(*box)
    missing = needed.difference(held.buffer(AREA_SLACK_DEG))
    return None if missing.is_empty else missing


def finer_held(path, needed, box, sparse=None):
    """The coarsest held raster, finer than ``path``'s own resolution, of
    the same cell, provider and rung that covers the need (and is not
    ``sparse``); or ``None``."""
    folder = os.path.dirname(path)
    match = _CELL_NAME.match(os.path.basename(path))
    tile = next((os.path.basename(folder)[:-len(suffix)]
                 for suffix in _CELL_FOLDERS if folder.endswith(suffix)),
                None)
    if match is None or tile is None:
        return None
    found = []
    for suffix in _CELL_FOLDERS:
        sibling = os.path.join(os.path.dirname(folder), tile + suffix)
        try:
            names = os.listdir(sibling)
        except OSError:
            continue
        for name in names:
            other = _CELL_NAME.match(name)
            if (other is not None and other.group(1) == match.group(1)
                    and float(other.group(2)) < float(match.group(2))):
                found.append((-float(other.group(2)),
                              os.path.join(sibling, name)))
    for (_metres, candidate) in sorted(found):
        if missing_area(candidate, needed, box) is None and not (
                sparse is not None and sparse(candidate)):
            return candidate
    return None


def obtain_cell(path, fetch, box, resolution_m, constant, needed=None,
                refresh=False, partial=None, sparse=None):
    """Make the cell raster ``path`` present: ``(outcome, detail)``.

    ``fetch(destination)`` asks the provider (a provenance record, or
    ``None`` for no coverage); ``constant(raster)`` says a raster is one
    value everywhere.  ``sparse(raster)`` says it holds too little to answer
    the need (no coverage, #2315).  ``partial``: another cache's raster of this very
    cell, the merge's start when ``path`` is not there.  ``detail`` of an
    ``OK`` is the provenance, or ``None`` when another flight wrote it."""
    def work(destination):
        return _fetch_missing(path, destination, fetch, box, resolution_m,
                              constant, needed, refresh, partial, sparse)

    if _write_refused_by_armed_guard(path):
        # A harness build is not a refresh event: what is held stands.
        if os.path.isfile(path) and not refresh:
            return (OK, None)
        return work(path)
    answers = []

    def transfer(temporary, _stop):
        scratch = fetch_scratch.scratch_destination(path)
        try:
            (outcome, detail) = answer = work(scratch)
            if outcome != OK and UI.red_flag:
                return DOWNLOADS.STOPPED
            answers.append(answer)
            if outcome == RAISED:
                return DOWNLOADS.FAILED
            if outcome != OK:
                return DOWNLOADS.INVALID
            fetch_scratch.land(scratch, temporary)
            return DOWNLOADS.READY
        finally:
            fetch_scratch.discard(scratch)

    def usable(candidate):
        return (os.path.isfile(candidate)
                and missing_area(candidate, needed, box) is None)

    root = native_store.store_root()
    resource = DOWNLOADS.Resource(
        os.path.abspath(path), _question(needed), path, is_valid=usable,
        state_dir=os.path.join(root, "cells") if root else None)
    if not refresh:
        (outcome, at) = DOWNLOADS.last_outcome(resource)
        if (outcome == DOWNLOADS.INVALID and time.time() - at < NEGATIVE_S
                and not os.path.isfile(path)
                and DOWNLOADS.last_question(resource) == resource.url):
            return (NO_DATA, None)
    result = DOWNLOADS.fetch(resource, refresh=refresh, transfer=transfer,
                             should_stop=lambda: UI.red_flag)
    if answers and (answers[0][0] != OK or result.ok):
        return answers[0]
    if result.ok:
        return (OK, None)
    if result.status == DOWNLOADS.INVALID and not answers:
        return (NO_DATA, None)
    return (RAISED, result.error or TransientFetchError(
        "the cell's fetch was stopped" if result.status == DOWNLOADS.STOPPED
        else "the cell's fetch failed in the build this one waited for"))


def _fetch_missing(path, destination, fetch, box, resolution_m, constant,
                   needed, refresh, partial, sparse=None):
    """The flight's work: the finer held cell, else what is missing from
    the provider, merged with what is held."""
    base = None
    if not refresh:
        base = next((held for held in (path, partial)
                     if held and held != destination
                     and os.path.isfile(held)), None)
        finer = None if base else finer_held(path, needed, box, sparse)
        if finer and has_gdal:
            detail = _derive(finer, box, resolution_m, destination)
            if detail is not None:
                return _unless_sparse(destination, sparse, detail)
        elif not base and finer_held(path, needed, box):
            return (NO_DATA, None)      # asked at a finer size: nothing there
    area = missing_area(base, needed, box) if base else needed
    try:
        if base and area is None:             # held whole, in the other cache
            shutil.copyfile(base, destination)
            return _unless_sparse(destination, sparse,
                                  {"held_as": os.path.basename(base)})
        with needing(area) as need:
            detail = fetch(destination)
        if detail is None and base is None:
            return (NO_DATA, None)
        if base is None and sparse is not None and sparse(destination):
            os.remove(destination)
            return (NO_DATA, None)
        fresh = (destination if detail is not None
                 and not constant(destination) else None)
        if fresh is None and base is None:
            return (CONSTANT, None)
        if base is None:
            if need.limited:
                _stamp(destination, needed)
        else:
            _merge(base, fresh, destination, area if need.limited
                   or fresh is None else None)
        detail = detail or {"merged_from": os.path.basename(base)}
        if base == partial and base != path:
            return _unless_sparse(destination, sparse, detail)
        return (OK, detail)      # ``path`` itself, with the area it now holds
    except Exception as error:
        return (RAISED, error)


def _question(needed):
    """What a flight asks for: a no-coverage over one shore strip does not
    answer who needs another area of the same raster."""
    return "" if needed is None else "area:" + hashlib.sha256(
        needed.wkb).hexdigest()[:16]


def _unless_sparse(destination, sparse, detail):
    """``OK`` with ``detail``; ``NO_DATA``, the raster gone, when it holds
    too little to answer the need."""
    if sparse is None or not sparse(destination):
        return (OK, detail)
    os.remove(destination)
    return (NO_DATA, None)


def _derive(finer, box, resolution_m, destination):
    """``destination`` cut from the finer held raster; its record."""
    if not warp_vsicurl_sources_to_geotiff(
            [finer], box, resolution_m, destination, value_floor_m=-12000.0):
        return None
    carry_base_witness(finer, destination)
    held = _held_area(finer)
    if held is not None:            # a strip's cut holds that strip, no more
        _stamp(destination, held)
    UI.vprint(2, "   Elevation cell", os.path.basename(destination),
              "cut from the held", os.path.basename(finer))
    return {"derived_from": os.path.basename(finer),
            "bounding_box_wgs84": list(box), "resolution_m": resolution_m}


def _stamp(raster, area):
    from shapely import to_wkt

    dataset = gdal.Open(raster, gdal.GA_Update)
    dataset.SetMetadataItem(AREA_ITEM, to_wkt(area, rounding_precision=7))
    dataset = None


def _merge(base, fresh, destination, area):
    """``base`` with its voids filled from ``fresh`` (``None``: nothing
    more to be had there) written to ``destination``, recording the union
    of ``base``'s area and ``area`` (``None``: the whole cell)."""
    held = gdal.Open(base)
    values = held.ReadAsArray()
    nodata = held.GetRasterBand(1).GetNoDataValue()
    if fresh is not None:
        dataset = gdal.Open(fresh)
        new = dataset.ReadAsArray()
        if new.shape != values.shape:
            raise TransientFetchError("the cell's grid moved: %s / %s"
                                      % (new.shape, values.shape))
        void = values == nodata
        values[void] = new[void]
        dataset = None
    known = _held_area(base)
    written = gdal.GetDriverByName("GTiff").CreateCopy(
        destination + ".merged", held,
        options=["COMPRESS=DEFLATE", "PREDICTOR=3", "TILED=YES"])
    held = None
    written.GetRasterBand(1).WriteArray(values)
    if area is None or known is None:
        written.SetMetadataItem(AREA_ITEM, None)
    written.FlushCache()
    written = None
    if fresh is not None:
        carry_base_witness(fresh, destination + ".merged")
    os.replace(destination + ".merged", destination)
    if area is not None and known is not None:
        _stamp(destination, known.union(area))
