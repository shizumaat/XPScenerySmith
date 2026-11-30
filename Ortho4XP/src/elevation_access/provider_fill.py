"""Provider fill: masking the constant a server serves beyond its data (#1340).

A national coverage service asked for a box that runs past its survey
extent can answer the missing part with a constant FILL -- most often
exactly ``0.0`` -- instead of nodata.  The whole-raster case is the
flat-fill rule (:func:`elevation_access.warp.inset_carries_no_relief`,
#1171).  This module is the PARTIAL case: real terrain over part of the
box and the fill over the rest (YMML from AUSTRALIA5M: 62.7 % of the
pixels exactly 0.0, real ground at 84-138 m beside them, so the airport
was baked into a 0 m pit with ~110 m cliffs).

THE RULE.  A region is the provider's fill, and becomes nodata, when ALL
of these hold:

1. it is ONE 8-connected region of pixels holding EXACTLY one value
   (zero variance) -- ``0.0`` or a value the provider declares as its
   fill (``provider_fill_value=`` in its ``.elv``, ``;``-separated);
2. it is LARGE: at least ``PROVIDER_FILL_MIN_REGION_FRAC`` of the
   raster's pixels;
3. it touches the delivered box EDGE or covers the box CENTRE (the
   airport the box was cut around);
4. it is not the whole raster -- a raster that is one value everywhere is
   the flat-fill rule's, never this one's;
5. the value is DECLARED as the provider's fill, or the ground bordering
   the region stands at least ``PROVIDER_FILL_STEP_M`` away from it (the
   median of a ring ``PROVIDER_FILL_SMEAR_PX`` .. ``+WITNESS_PX`` pixels
   out).  That border step is the airport-far-above-the-fill test read
   from the raster itself, so a cached file can be re-judged without an
   airport record.

WHY COASTAL 0 m TERRAIN SURVIVES.  Genuine lidar sea is often exact 0.0
over a large, edge-connected region -- conditions 1-4 hold for it.  But
its shore rises out of the sea: the ground bordering it sits within a
few metres of 0, so condition 5 fails unless the provider has declared 0
as its fill (a provider that serves 0 for "no survey" everywhere, which
loses nothing over water: the base DEM models the sea there).  A
hydro-flattened lake is constant at its surface height, which is neither
0 nor a declared fill.  The known residue: a fill bordered by ground
within ``PROVIDER_FILL_STEP_M`` of it (a survey edge on a low coast) is
not caught unless the provider declares its fill.

THE BASE WITNESS (#2337).  A large coastal region can be true sea AND
fill at once (SPAIN5M serves 0 for the sea off Melilla and for Morocco
behind it): its border is then mostly shore, and condition 5 is silent
over 600 m mountains.  So where condition 5 does not fire, the region is
also read against the BASE DEM: ground the base reads, more than
``PROVIDER_FILL_SMEAR_PX`` pixels and two base postings deep, at least
``PROVIDER_FILL_STEP_M`` above the value is fill there, together with the
land connected to it; the part over the base's sea stays, for the lidar
shoreline.  (A strip narrower than four postings is the base's own
smeared shore, not land.)  Without a base the witness is silent.  It
leaves nothing it would take again; the sea it leaves would border the
new nodata, where condition 5 could fire on the next build, so the
raster carries ``_WITNESSED_ITEM`` and condition 5 asks it no more.

A masked pixel is rewritten as the raster's nodata (``-32768`` when it
declares none) so EVERY reader -- the valid-fraction rule, the bake, the
flat-site and smoothing coverage, the probes -- sees the masked raster;
there is no second reader to keep in step.  ``PROVIDER_FILL_SMEAR_PX``
pixels of the rim go with the region: the warp's bilinear resampling
smears the fill into the first pixels of real ground.
"""

import os

import numpy

from elevation_access.gdal_support import gdal, has_gdal

__all__ = [
    "PROVIDER_FILL_DECLARATION_KEY",
    "PROVIDER_FILL_MIN_REGION_FRAC",
    "PROVIDER_FILL_STEP_M",
    "carry_base_witness",
    "declared_provider_fills",
    "mask_provider_fill",
    "provider_fill_region",
]

#: The ``.elv`` key a provider declares its fill value(s) with.
PROVIDER_FILL_DECLARATION_KEY = "provider_fill_value"

#: Condition 2: the region's share of the raster's pixels.
PROVIDER_FILL_MIN_REGION_FRAC = 0.01

#: Condition 5: the border step (metres) that marks an undeclared fill.
PROVIDER_FILL_STEP_M = 20.0

#: Pixels of the region's rim taken with it (resampling smear).
PROVIDER_FILL_SMEAR_PX = 3

#: Width (pixels) of the witness ring read beyond the smear.
PROVIDER_FILL_WITNESS_PX = 3

#: Nodata written into a raster that declares none.
PROVIDER_FILL_NODATA = -32768.0

#: The base witness's unit: the coarsest base posting (3 arc-seconds).
BASE_POSTING_DEG = 1.0 / 1200.0

#: The metadata item of a raster the base witness has cleaned.
_WITNESSED_ITEM = "PROVIDER_FILL_BASE_WITNESSED"

_EIGHT = numpy.ones((3, 3), dtype=bool)


def declared_provider_fills(definition):
    """The fill values ``definition`` declares (``provider_fill_value=``),
    as a tuple of floats; ``()`` when it declares none."""
    raw = str((definition or {}).get(PROVIDER_FILL_DECLARATION_KEY) or "")
    fills = []
    for token in raw.split(";"):
        try:
            fills.append(float(token.strip()))
        except ValueError:
            continue
    return tuple(fills)


def _grow(mask, pixels):
    """``mask`` dilated by ``pixels`` in all 8 directions."""
    from scipy import ndimage

    if pixels <= 0:
        return mask
    return ndimage.binary_dilation(mask, structure=_EIGHT,
                                   iterations=pixels)


def _candidate_regions(values, valid, fill_value, min_cells):
    """The 8-connected regions of ``valid`` pixels equal to ``fill_value``
    that are large (condition 2) and touch the edge or the centre
    (condition 3), as boolean masks."""
    from scipy import ndimage

    equal = valid & (values == fill_value)
    if int(equal.sum()) < min_cells:
        return []
    (labels, count) = ndimage.label(equal, structure=_EIGHT)
    if count == 0:
        return []
    sizes = numpy.bincount(labels.ravel())
    anchored = set(numpy.unique(numpy.concatenate((
        labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1]))).tolist())
    (height, width) = values.shape
    anchored.add(int(labels[height // 2, width // 2]))
    anchored.discard(0)
    return [labels == label for label in sorted(anchored)
            if sizes[label] >= min_cells]


def _border_step_m(values, valid, region, fill_value):
    """Condition 5's witness: |median of the ring beyond the smear - fill|,
    or ``None`` when no valid pixel borders the region there."""
    inner = _grow(region, PROVIDER_FILL_SMEAR_PX)
    outer = _grow(inner, PROVIDER_FILL_WITNESS_PX)
    ring = outer & ~inner & valid & (values != fill_value)
    if not ring.any():
        return None
    return abs(float(numpy.median(values[ring])) - float(fill_value))


def _square(mask, radius, erode=False):
    """``mask`` dilated (or eroded) by a ``(rows, columns)`` half-width
    box; the raster's edge neither adds to it nor takes from it."""
    from scipy import ndimage

    out = mask.astype(numpy.uint8)
    run = ndimage.minimum_filter1d if erode else ndimage.maximum_filter1d
    for axis in (0, 1):
        out = run(out, 2 * int(radius[axis]) + 1, axis=axis, mode="nearest")
    return out.astype(bool)


def _fill_over_base_land(region, fill_value, base_heights, radius):
    """The pixels of ``region`` that lie over the base's land (THE BASE
    WITNESS), or ``None``.  ``base_heights(rows, columns)`` gives the base
    over two pixel slices (NaN where unknown) or ``None``; ``radius`` is
    two base postings in (row, column) pixels."""
    from scipy import ndimage

    rows = numpy.flatnonzero(region.any(axis=1))
    columns = numpy.flatnonzero(region.any(axis=0))
    # a window reaching past the region, so only the raster's edge is one
    window = tuple(
        slice(max(int(span[0]) - reach, 0),
              min(int(span[-1]) + reach + 1, size))
        for (span, reach, size) in zip(
            (rows, columns), radius, region.shape, strict=True))
    base = base_heights(*window)
    if base is None:
        return None
    above = numpy.nan_to_num(base - numpy.float32(fill_value), nan=0.0)
    inside = region[window]
    clear = inside & (above >= PROVIDER_FILL_STEP_M)
    if not clear.any():
        return None
    core = _square(clear, radius, erode=True)
    if not core.any():
        return None
    # opened by the core's own radius: the base's smeared shore is no land
    land = _square(_square(inside & (above > 0.0), radius, erode=True),
                   radius) & inside & (above > 0.0)
    (labels, _count) = ndimage.label(land, structure=_EIGHT)
    kept = numpy.unique(labels[core])
    out = numpy.zeros_like(region)
    out[window] = numpy.isin(labels, kept[kept > 0])
    return out


def provider_fill_region(values, valid, declared_fills=(),
                         base_heights=None, base_radius=(0, 0),
                         witnessed=False):
    """The pixels of ``values`` that are a provider's fill (the module
    rule), as ``(mask, fill_value, over_base)``; ``mask`` is ``None`` when
    none is.  ``over_base``: the base witness took part of a region.

    ``valid`` is the boolean mask of pixels holding data.  ``mask`` covers
    the qualifying regions plus their ``PROVIDER_FILL_SMEAR_PX`` rim,
    restricted to valid pixels.  ``base_heights`` / ``base_radius`` are
    :func:`_fill_over_base_land`'s (``None``: no base to ask);
    ``witnessed``: the raster was cleaned by it before."""
    total_valid = int(valid.sum())
    if total_valid == 0:
        return (None, None, False)
    min_cells = max(1, int(PROVIDER_FILL_MIN_REGION_FRAC * values.size))
    declared = {float(value) for value in declared_fills}
    mask = numpy.zeros(values.shape, dtype=bool)
    found = None
    over_base = False
    for fill_value in sorted({0.0} | declared):
        for region in _candidate_regions(values, valid, fill_value,
                                         min_cells):
            if int(region.sum()) >= total_valid:
                continue                    # condition 4: flat-fill rule's
            if fill_value not in declared:
                step = (None if witnessed else
                        _border_step_m(values, valid, region, fill_value))
                if step is None or step < PROVIDER_FILL_STEP_M:
                    over_land = base_heights and _fill_over_base_land(
                        region, fill_value, base_heights, base_radius)
                    if not isinstance(over_land, numpy.ndarray):
                        continue
                    over_base = True
                    mask |= over_land
                    # the smear is ground beside the fill, never the sea
                    mask |= (_grow(over_land, PROVIDER_FILL_SMEAR_PX)
                             & valid & ~region)
                    found = fill_value if found is None else found
                    continue
            mask |= _grow(region, PROVIDER_FILL_SMEAR_PX) & valid
            found = fill_value if found is None else found
    if found is None:
        return (None, None, False)
    return (mask, found, over_base)


def _base_reader(dataset, base_at):
    """``(base_heights, radius)`` for :func:`provider_fill_region` over an
    EPSG:4326 raster; ``(None, (0, 0))`` for any other."""
    (west, dx, skew_x, north, skew_y, dy) = dataset.GetGeoTransform()
    if base_at is None or skew_x or skew_y or not 0 < dx < 1 or not -1 < dy < 0:
        return (None, (0, 0))

    def read(rows, columns):
        return base_at(
            west + (numpy.arange(columns.start, columns.stop) + 0.5) * dx,
            north + (numpy.arange(rows.start, rows.stop) + 0.5) * dy)

    return (read, tuple(
        max(PROVIDER_FILL_SMEAR_PX, int(numpy.ceil(2 * BASE_POSTING_DEG / d)))
        for d in (-dy, dx)))


def carry_base_witness(source_path, raster_path):
    """Mark ``raster_path``, made from ``source_path``, as cleaned by the
    base witness when its source was."""
    if source_path and raster_path and gdal.Open(
            source_path).GetMetadataItem(_WITNESSED_ITEM):
        dataset = gdal.Open(raster_path, gdal.GA_Update)
        dataset.SetMetadataItem(_WITNESSED_ITEM, "1")
        dataset = None


def mask_provider_fill(raster_path, declared_fills=(), before_write=None,
                       base_at=None):
    """Rewrite the provider fill in ``raster_path`` as nodata, in place.

    Returns the record of what was masked -- ``{"fill_value",
    "masked_fraction", "valid_fraction"}`` (fractions of the raster's
    pixels; ``valid_fraction`` is the TRUE coverage after the mask) -- or
    ``None`` when the raster holds no fill (or cannot be read).
    Idempotent: a masked raster holds no fill, so a second call is a
    read and ``None``.  ``before_write(raster_path)`` is called only when
    the raster IS rewritten (the caller's write declaration).
    ``base_at(longitudes, latitudes)`` reads the base DEM for THE BASE
    WITNESS (:func:`O4_Land_Witness.base_heights`)."""
    if not has_gdal or not os.path.isfile(raster_path):
        return None
    try:
        dataset = gdal.Open(raster_path)
        band = dataset.GetRasterBand(1)
        nodata = band.GetNoDataValue()
        values = band.ReadAsArray()
        witnessed = bool(dataset.GetMetadataItem(_WITNESSED_ITEM))
        (base_heights, radius) = _base_reader(dataset, base_at)
    except Exception:
        return None
    if values is None or values.size == 0:
        return None
    valid = numpy.isfinite(values)
    if nodata is not None:
        valid &= values != nodata
    try:
        (mask, fill_value, over_base) = provider_fill_region(
            values, valid, declared_fills, base_heights, radius, witnessed)
    except ImportError:                                  # pragma: no cover
        return None
    if mask is None:
        return None
    if before_write is not None:
        before_write(raster_path)
    nodata = PROVIDER_FILL_NODATA if nodata is None else nodata
    values = values.astype(numpy.float32)
    values[mask] = nodata
    scratch = _write_masked_copy(dataset, raster_path, values, nodata)
    if over_base:
        copy = gdal.Open(scratch, gdal.GA_Update)
        copy.SetMetadataItem(_WITNESSED_ITEM, "1")
        copy = None          # flushed before the swap
    band = None
    dataset = None           # release the source before the swap (Windows)
    os.replace(scratch, raster_path)
    remaining = valid & ~mask
    return {
        "fill_value": float(fill_value),
        "masked_fraction": round(float(mask.mean()), 6),
        "valid_fraction": round(float(remaining.mean()), 6),
    }


def _write_masked_copy(dataset, raster_path, values, nodata):
    """Write a copy of ``dataset`` carrying ``values`` and ``nodata`` beside
    ``raster_path`` and return its path -- metadata, georeferencing and the
    vertical-unit stamp kept.  The caller closes ``dataset`` and swaps the
    copy in, so a reader never sees half a file (and Windows, which refuses
    to replace a file with an open handle, can make the swap)."""
    memory = gdal.GetDriverByName("MEM").CreateCopy("", dataset)
    band = memory.GetRasterBand(1)
    band.SetNoDataValue(float(nodata))
    band.WriteArray(values)
    scratch = raster_path + ".fillmask.tif"
    written = gdal.GetDriverByName("GTiff").CreateCopy(
        scratch, memory,
        options=["COMPRESS=DEFLATE", "PREDICTOR=3", "TILED=YES"])
    del written                      # close the GTiff handle before the swap
    memory = None
    return scratch
