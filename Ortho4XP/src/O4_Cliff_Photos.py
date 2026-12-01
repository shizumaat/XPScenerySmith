"""A build's photos, small, for the cliff overlay's shadow read (#2102).

``O4_Cliff_Shade`` needs the luminance of the photo under and around each
cliff region while the DSF is built, before the photos are converted.  This
module gives one photo's pixels at a small size, from ONE canonical source
whatever the tile folder holds (#2308):

1. the orthophoto JPEG the converter reads, decoded at 1/8 scale
   (``Image.draft``);
2. when the build downloads imagery, that JPEG fetched now through the
   imagery step's own locked download (``O4_Imagery_Utils
   .build_jpeg_ortho``): the step finds it present and does not fetch it
   twice.  With ``skip_downloads`` nothing is fetched.

The folder's converted ``textures/*.dds`` is never read: it is this
build's own output (colour-harmonized, provider-blended, masked and DXT
compressed), so it exists only on a rebuild and cannot decode to the
JPEG's pixels; reading it made a fresh folder's first DSF differ from
every later build of the same code and inputs.

None when no source gives it: the photo is not sampled.
"""
from __future__ import annotations

import os
import sys

import numpy
import O4_Geo_Utils as GEO

__all__ = ["SAMPLE_PX", "luma_reader", "photo_lookup", "photo_reader"]

#: The size (pixels) photos are read at: 9.5 m a pixel at ZL16.
SAMPLE_PX = 256


def photo_lookup(dico_customzl, mesh_zl):
    """``photo_at(lonlat (k, 2))``: each point's photo attributes, as the
    DSF's triangles take them (None off the dictionary)."""
    def photo_at(lonlat):
        return [dico_customzl.get(GEO.wgs84_to_orthogrid(lat, lon, mesh_zl))
                for lon, lat in lonlat]
    return photo_at


def _from_jpeg(path):
    from PIL import Image
    with Image.open(path) as im:
        im.draft("RGB", (SAMPLE_PX, SAMPLE_PX))
        return numpy.asarray(im.convert("RGB").resize((SAMPLE_PX,
                                                        SAMPLE_PX)))


def _jpeg_path(tile, attrs, drop=None):
    import O4_Imagery_Utils as IMG
    try:
        folder, name = IMG._source_jpeg_location(tile, *attrs, drop=drop)
    except (KeyError, TypeError):       # a combined or unknown provider
        return None
    return os.path.join(folder, name)


def _downloads_on():
    """True when the running tile build downloads imagery."""
    tile_utils = sys.modules.get("O4_Tile_Utils")
    return tile_utils is not None and not getattr(tile_utils,
                                                  "skip_downloads", True)


def photo_reader(tile, fetch=None):
    """``read_photo(attrs)``: the photo's (s, s, 3) pixels or None.
    ``fetch`` (default: the build downloads imagery) allows source 2.
    ``tile.build_dir`` is not read (#2308)."""
    fetch = _downloads_on() if fetch is None else fetch

    def read_photo(attrs):
        return _read(tile, attrs, _jpeg_path(tile, attrs), fetch, _from_jpeg)
    return read_photo


def _read(tile, attrs, jpeg, fetch, decode):
    if jpeg is None:
        return None
    if not os.path.isfile(jpeg) and fetch:
        import O4_Imagery_Utils as IMG
        try:
            IMG.build_jpeg_ortho(tile, *attrs)
        except Exception:       # the imagery step retries and reports
            return None
    try:
        return decode(jpeg)
    except OSError:
        return None


def _luma(path):
    from PIL import Image
    with Image.open(path) as im:
        im.draft("L", im.size)
        return numpy.asarray(im.convert("L"))


def luma_reader(tile):
    """``read(attrs)``: the (s, s) luma of the photo at the texture's own
    zoom, or None: a build that fetches placeholders reads the full photo
    when it is held, and never asks for it."""
    import O4_Imagery_Placeholder as PLACEHOLDER
    fetch = _downloads_on() and not PLACEHOLDER.drop(tile)

    def read(attrs):
        return _read(tile, attrs, _jpeg_path(tile, attrs, drop=0), fetch,
                     _luma)
    return read
