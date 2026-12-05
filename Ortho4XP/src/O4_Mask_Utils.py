import collections
import contextlib
import os
import sys
import threading
import time
import queue
from math import atan, ceil, floor
import numpy
from PIL import Image, ImageDraw, ImageFilter, ImageOps
from scipy.ndimage import uniform_filter1d
import skfmm
import O4_Bathymetry_Band as BATHYBAND
import O4_Bathymetry_Coarse as COARSE
import O4_Coastal_Foam_Edge as FOAM
import O4_Shore_Feather as SHORE
import O4_DEM_Utils as DEM
import O4_File_Names as FNAMES
import O4_UI_Utils as UI
import O4_Geo_Utils as GEO
import O4_Proj_Runtime as PROJRT
import O4_Imagery_Utils as IMG
import O4_OSM_Utils as OSM
import O4_Vector_Utils as VECT
import O4_Triangle_Run as TRIANGLE_RUN
import O4_Machine_Slots as MACHINE_SLOTS
import O4_Mesh_IO as MESH_IO
import O4_Mask_Water_Squares as WATER_SQUARES
import O4_Unpatched_Airports as UNPATCHED
from O4_Parallel_Utils import parallel_execute

mask_altitude_above = 0.5

# OpenStreetMap shallow-water fallback (spec section 4.4): where no fine
# bathymetry covers a tile, mapped shallow-water polygons are treated as
# water of an assumed constant depth per category, faded over
# SHALLOW_WATER_EDGE_FADE_M at the polygon edge (the drop-off).  Each
# category keeps its own cached Overpass query.  Reef flats are awash to
# a couple of metres; tidal flats (lagoons like the Ria Formosa, the
# Waddenzee) sit shallower still.
SHALLOW_WATER_CATEGORIES = (
    ("reef", ('way["natural"="reef"]', 'relation["natural"="reef"]'), 2.0),
    (
        "tidalflat",
        (
            'way["wetland"="tidalflat"]',
            'relation["wetland"="tidalflat"]',
        ),
        1.0,
    ),
)
SHALLOW_WATER_EDGE_FADE_M = 150.0
# Mask squares straddle tile edges (the orthophoto grid never aligns
# with integer degrees), so the fallback query reaches into the
# neighbouring tiles: flats polygons lying wholly beyond the tile line
# still rasterize into the shared straddling squares, and the two
# tiles' copies of such a square agree.  The reach is exactly the union
# of the squares the tile's masks draw plus the alpha's edge-fade pad
# (:func:`_shallow_water_query_margins`), taken on the grid of the
# COARSEST offered ``mask_zl`` (O4_Cfg_Vars: 14, 15, 16) so the one
# per-tile cache serves every mask_zl setting.  It is per side and at
# most ~0.36 degrees; the former flat 0.5 degrees reached a further
# regional extract for a sliver of land no square ever draws (#1919:
# tile +53+009 downloaded detmold-regbez, whose polygon tops out at
# 52.53 N, for its 52.5 N margin edge).
SHALLOW_WATER_REACH_ZL = 14
# Cache schema for the shallow-water categories: bumped when the query
# bbox gained the margin so pre-margin caches re-download once.  The
# square-union reach lies inside the former 0.5-degree box, so caches
# stamped "margin-0.5" are supersets and stay valid.
SHALLOW_WATER_CACHE_SCHEMA = "margin-0.5"
# Where the measured bathymetry band's coverage simply ENDS while the
# water is still shallow — intertidal lidar that stops at the waterline,
# the band's own outer limit on a wide shallow shelf, an airport-radius
# gate boundary — the depth ramp cannot complete and the alpha would
# fall off a cliff quantized at the band's 10 m pixels (the "jagged
# squares" seen at the Ria Formosa, 2026-07-16).  The alpha is instead
# feathered across the data/nodata boundary over this distance; where
# the ramp does complete inside the data (Kauai) the feather multiplies
# near-zero values and changes nothing.
BATHYMETRY_COVERAGE_FADE_M = 150.0
# Mask workers spend nearly all their time in GIL-releasing numpy/scipy/PIL
# calls (profiled 2026-07-15), so threads scale with cores; capped to keep
# the per-worker image working set (a few hundred MB) in check.  Each
# worker past the first holds a machine slot (#1225; RULINGS 2026-10-22l:
# slots are demand-allocated and returned promptly), which replaced the
# 2026-07-17 full-width rule.
masks_build_slots = max(2, min(12, (os.cpu_count() or 4) - 2))
#: The memory a mask worker's slot reserves on the machine ledger.
MASK_WORKER_GB = 1.0

################################################################################
def mask_name_for_texture(tile, til_x_left, til_y_top, zl, *args):
    if int(zl) < tile.mask_zl:
        return ""
    factor = 2 ** (zl - tile.mask_zl)
    m_til_x = (int(til_x_left / factor) // 16) * 16
    m_til_y = (int(til_y_top / factor) // 16) * 16
    rx = int((til_x_left - factor * m_til_x) / 16)
    ry = int((til_y_top - factor * m_til_y) / 16)
    return os.path.join(
        FNAMES.mask_dir(tile.lat, tile.lon),
        FNAMES.legacy_mask(m_til_x, m_til_y)
        )
################################################################################

################################################################################
# A mask square whose crop never exceeds this value is ALL WATER: no
# texture-side mask is written for it and no land pixel exists in it.
ALL_WATER_MAX = 30

# THE MASK-SQUARE MEMO (issue #850): ``land_class_for_texture`` crops one
# texture out of a 4096 px mask square, and a lazily opened PNG decodes the
# WHOLE square for every crop.  ``build_dsf`` asks for ~16 textures per
# square (HK +22+113: 240 calls, 16 squares, 22.7 s of PNG decoding), so it
# holds the decoded squares for the duration of the step.  Scoped to the
# calling thread (``threading.local``): the imagery workers that read the
# same squares concurrently keep their own uncached path, and nothing
# outlives the step.  A hit returns the crop of the same decoded pixels, so
# the masks and the DSF are byte-identical with and without it.
_square_memo = threading.local()
MASK_SQUARE_MEMO_SIZE = 16          # 16 squares x 16 MB (L, 4096 px) peak


@contextlib.contextmanager
def mask_square_memo(max_squares: int = MASK_SQUARE_MEMO_SIZE):
    """Hold decoded mask squares (LRU, ``max_squares``) on this thread for
    the ``with`` block; keyed on path, mtime and size."""
    _square_memo.cache = collections.OrderedDict()
    _square_memo.max_squares = max_squares
    try:
        yield
    finally:
        _square_memo.cache = None


def _open_mask_square(mask_file):
    """The mask square at ``mask_file`` as a PIL image — decoded once per
    :func:`mask_square_memo` scope, lazily opened outside one."""
    cache = getattr(_square_memo, "cache", None)
    if cache is None:
        return Image.open(mask_file)
    stat = os.stat(mask_file)
    key = (mask_file, stat.st_mtime_ns, stat.st_size)
    square = cache.get(key)
    if square is None:
        square = Image.open(mask_file)
        square.load()
        cache[key] = square
        if len(cache) > _square_memo.max_squares:
            cache.popitem(last=False)
    else:
        cache.move_to_end(key)
    return square


def land_class_for_texture(tile, til_x_left, til_y_top, zl):
    """THE tri-state land knowledge of one texture: ``(land_class, crop)``.

    ``land_class`` is ``"land"`` (no mask square covers the texture, or
    the texture's zoom level is below ``mask_zl``: all land), ``"water"``
    (the square's crop never exceeds :data:`ALL_WATER_MAX`: all water,
    no mask is written) or ``"mask"`` (``crop`` is the ``L`` image of the
    square cropped to the texture — 255 land, 0 water, feathered over
    ``masks_width`` m in between).  ``crop`` is ``None`` for the first
    two.  ONE crop code path (colour-harmonization spec §2.1): the DSF
    step's :func:`needs_mask` and the harmonizer's land statistics both
    read it, so "land" means the same thing to both.
    """
    if int(zl) < tile.mask_zl:
        return "land", None
    factor = 2 ** (zl - tile.mask_zl)
    m_til_x = (int(til_x_left / factor) // 16) * 16
    m_til_y = (int(til_y_top / factor) // 16) * 16
    rx = int((til_x_left - factor * m_til_x) / 16)
    ry = int((til_y_top - factor * m_til_y) / 16)
    mask_file = os.path.join(
        FNAMES.mask_dir(tile.lat, tile.lon),
        FNAMES.legacy_mask(m_til_x, m_til_y)
        )
    if not os.path.isfile(mask_file):
        return "land", None
    big_img = _open_mask_square(mask_file)
    x0 = int(rx * 4096 / factor)
    y0 = int(ry * 4096 / factor)
    small_img = big_img.crop((x0, y0, x0 + 4096 // factor, y0 + 4096 // factor))
    small_array = numpy.array(small_img, dtype=numpy.uint8)
    if small_array.max() <= ALL_WATER_MAX:
        return "water", None
    return "mask", small_img


def needs_mask(tile, til_x_left, til_y_top, zl, *args):
    """The mask crop to imprint on a texture, or ``False`` when the
    texture needs none (all land OR all water — :func:`land_class_for_texture`
    tells the two apart)."""
    land_class, crop = land_class_for_texture(tile, til_x_left, til_y_top, zl)
    return crop if land_class == "mask" else False
################################################################################

################################################################################
def _refuse_on_broken_proj() -> bool:
    """Report and abort the step when the PROJ runtime failed its self-check.

    A broken PROJ runtime silently degrades a tile (every elevation inset
    fetch fails and the build continues on base DEM only), so the step
    refuses instead — docs/specs/proj-runtime-robustness-spec.md.
    """
    reason = PROJRT.refuse_reason()
    if not reason:
        return False
    UI.lvprint(
        0,
        "ERROR: PROJ runtime is broken — builds are disabled to avoid a "
        "silently degraded tile.",
    )
    UI.lvprint(0, reason)
    UI.exit_message_and_bottom_line("", code="app_component_broken")
    return True


################################################################################
def build_masks(tile, for_imagery=False):

    if UI.is_working:
        return 0
    UI.is_working = 1
    if _refuse_on_broken_proj():
        return 0

    # Which grey level for inland water equivalent ?
    im = Image.open(os.path.join(FNAMES.Utils_dir, "water_transition.png"))
    sea_level = im.getpixel((0, 127 * (1 - min(1, 0.1 + tile.ratio_water))))
    del im
    
    UI.red_flag = False
    UI.logprint(
        "Step 2.5 for tile lat=", tile.lat, ", lon=", tile.lon, ": starting."
    )
    UI.vprint(
        0,
        "\nStep 2.5 : Building masks for tile "
        + FNAMES.short_latlon(tile.lat, tile.lon)
        + " : \n--------\n",
    )

    timer = time.time()
    
    # Check we have a mesh for this tile
    if not os.path.exists(FNAMES.mesh_file(tile.build_dir, tile.lat, tile.lon)):
        UI.lvprint(
            0,
            "ERROR: Mesh file ",
            FNAMES.mesh_file(tile.build_dir, tile.lat, tile.lon),
            "absent.",
        )
        UI.exit_message_and_bottom_line("", code="earlier_step_missing")
        return 0
    
    # Custom extent: fall back to regular masks when the named extent is
    # not installed under Extents/ — a stale tile config must not degrade
    # the whole masks step (it used to warn once per mask square and, before
    # 2026-07-16, crashed every mask worker).
    # What this run builds NOT as asked (#853): named on the tile's
    # BuildDone as warnings, restated by every completed masks step.
    degraded = []
    custom_extent_code = tile.masks_custom_extent
    if custom_extent_code and custom_extent_code not in IMG.extents_dict:
        UI.lvprint(
            0,
            "WARNING: custom mask extent '" + str(custom_extent_code)
            + "' was not found under Extents/; building regular masks"
            + " instead.",
        )
        degraded.append({"code": "mask_extent_missing",
                         "detail": "masks_custom_extent=%s not under "
                                   "Extents/" % custom_extent_code,
                         "extent": str(custom_extent_code)})
        custom_extent_code = ""

    # Check or create dest dir
    dest_dir = (
        FNAMES.mask_dir(tile.lat, tile.lon)
        if not for_imagery
        else os.path.join(
            FNAMES.mask_dir(tile.lat, tile.lon), "Combined_imagery"
        )
    )
    if not os.path.exists(dest_dir):
        os.makedirs(dest_dir)
    
    # Select nearby meshes
    mesh_list = select_neighbor_meshes(tile)

    # Delete old masks
    UI.vprint(1, "-> Deleting existing masks")
    delete_old_masks_in_tile(tile, dest_dir)
    
    # Record water tris form mesh (and portions of nearby meshes)
    UI.vprint(1, "-> Reading mesh data")
    (dico_sea, dico_inland, coastline_sea_present) = record_water_tris(tile)

    UI.vprint(1, "-> Construction of the masks")

    # Bathymetry (docs/specs/coastal-bathymetry-spec.md sections 3-4):
    # resolve the masks_use_DEM_too tri-state.  "auto" engages exactly
    # when a bathymetry provider covers the tile (the band fetch answers
    # that); legacy "True" keeps the custom_dem land refinement AND gets
    # the depth ramp when a band exists; "False" is the pure vector fade.
    masks_dem_setting = str(tile.masks_use_DEM_too)
    bathymetry_band_vrt = None
    if masks_dem_setting in ("auto", "True"):
        # "auto" only engages on fine nearshore data; explicit True also
        # accepts the coarse global fallbacks (GEBCO and friends) and
        # the intertidal-only twins (exposed-flats lidar the mapped
        # fallback otherwise stands in for).
        bathymetry_band_vrt = BATHYBAND.ensure_bathymetry_band(
            tile,
            fine_nearshore_only=(masks_dem_setting == "auto"),
            intertidal_ok=(masks_dem_setting == "True"),
        )
    legacy_dem_refinement = masks_dem_setting == "True"
    # Auto mode: the global depth source fills the water no fine
    # source covers, wherever the sea is shallow (O4_Bathymetry_Coarse).
    coarse_fill = (
        COARSE.ensure_coarse_fill(tile, bathymetry_band_vrt)
        if masks_dem_setting == "auto" and dico_sea and coastline_sea_present
        else None
    )

    # OpenStreetMap shallow-water fallback (spec section 4.4): only where
    # measured bathymetry is unavailable — atolls, reef coasts and tidal
    # lagoons outside every fine provider's coverage still get their
    # mapped reef flats and tidal flats.  With auto mode's airport-radius
    # gate the band is deliberately partial, so the fallback also loads
    # alongside a gated band and fills the squares beyond the radius
    # (measured data still wins per square, below in build_mask).
    airport_gated_band = (
        bathymetry_band_vrt is not None
        and masks_dem_setting == "auto"
        and float(
            getattr(
                tile,
                "bathymetry_airport_radius_km",
                BATHYBAND.DEFAULT_AIRPORT_RADIUS_KM,
            )
        )
        > 0
    )
    shallow_water_categories = None
    if shallow_water_fallback_wanted(
        tile, dico_sea, coastline_sea_present, bathymetry_band_vrt,
        airport_gated_band
    ):
        tile.shallow_water_skipped = []
        shallow_water_categories = load_shallow_water_polygons(tile)
        degraded.extend(
            {"code": "mask_shallow_water_skipped", "category": category,
             "detail": "shallow-water fallback category %s skipped"
                       % category}
            for category in getattr(tile, "shallow_water_skipped", ()))

    if legacy_dem_refinement:
        try:
            fill_nodata = tile.fill_nodata or "to zero"
            source = (
                (";" in tile.custom_dem) and tile.custom_dem.split(";")[0]
            ) or tile.custom_dem
            tile.dem = DEM.DEM(
                tile.lat,
                tile.lon,
                source,
                fill_nodata,
                info_only=False,
                elevation_level=getattr(tile, "elevation_level", "auto"),
            )
        except:
            UI.exit_message_and_bottom_line(
                "\nERROR: Could not determine the appropriate elevation source.",
                " Please check your custom_dem entry.",
                code="elevation_source_unset",
            )
            return 0

    feather_pixels = int(
        _inland_shore_feather_m(tile)
        / GEO.webmercator_pixel_size(tile.lat + 0.5, tile.mask_zl)
    )

    mesh_tiles = [_mesh_degree_tile(name) for name in mesh_list]

    #################################
    def build_mask(til_x, til_y):

        (til_x_min, til_y_min) = GEO.wgs84_to_orthogrid(
            tile.lat + 1, tile.lon, tile.mask_zl)
        (til_x_max, til_y_max) = GEO.wgs84_to_orthogrid(
            tile.lat, tile.lon + 1, tile.mask_zl)
        if (til_x < til_x_min or til_x > til_x_max or til_y < til_y_min or 
            til_y > til_y_max):
            return 1

        pre_mask = build_water_pre_mask(til_x, til_y, mesh_list, dico_sea,
                                         dico_inland, sea_level, tile)
        if (til_x, til_y) not in dico_sea:
            # Inland water only, no sea in reach (#1981): the shore
            # feather, and the depth alpha where a source measures the
            # water — no sea fade, foam or extent.
            inland_mask = _inland_depth_mask(
                til_x, til_y, tile, pre_mask, sea_level, feather_pixels,
                bathymetry_band_vrt, coarse_fill)
            if inland_mask is not None:
                Image.fromarray(inland_mask).save(os.path.join(
                    dest_dir, FNAMES.legacy_mask(til_x, til_y)))
                UI.vprint(1, "   Created", FNAMES.legacy_mask(til_x, til_y),
                          "(inland shore)")
            return 1
        if legacy_dem_refinement:
            dem_array = build_dem_pre_mask(til_x, til_y, tile)
            pre_mask = numpy.maximum(pre_mask, dem_array)
            del(dem_array)

        (bathymetry_land, bathymetry_alpha) = (None, None)
        if bathymetry_band_vrt:
            (bathymetry_land, bathymetry_alpha) = build_bathymetry_arrays(
                til_x, til_y, tile, bathymetry_band_vrt)
            if bathymetry_land is not None:
                # The band's topo side refines the land pre-mask: measured
                # islets survive even when the OSM coastline misses them.
                pre_mask = numpy.maximum(pre_mask, bathymetry_land)

        shallow_water_alpha = None
        if shallow_water_categories is not None and (
            bathymetry_land is None and bathymetry_alpha is None
        ):
            # Measured bathymetry always wins: the mapped fallback only
            # fills squares the (possibly airport-gated) band left bare.
            shallow_water_alpha = build_shallow_water_alpha(
                til_x, til_y, tile, shallow_water_categories)

        coarse_alpha = None
        if coarse_fill is not None:
            coarse_alpha = COARSE.square_alpha(
                til_x, til_y, tile, coarse_fill, pre_mask == 0,
                (pre_mask > 0) & (pre_mask < 255), mesh_tiles)

        if custom_extent_code:
            custom_array = build_custom_pre_mask(
                til_x, til_y, sea_level, tile, custom_extent_code)

        if (
            (pre_mask.max() == 0)
            and (not custom_extent_code or custom_array.max() == 0)
            and (bathymetry_alpha is None or bathymetry_alpha.max() == 0)
            and (
                shallow_water_alpha is None
                or shallow_water_alpha.max() == 0
            )
            and coarse_alpha is None
        ):
            # Nothing to mask — but an offshore shallow (an atoll in a
            # full-sea square) still deserves a mask via the depth ramp
            # or the mapped shallow-water fallback.
            return 1
        
        
        blured_mask = blur_mask(pre_mask, tile, sea_level)

        # Land back to full 255, inland water feathered from the shore
        # down to its constant grey, sea keeping the blur fade; cropped
        # to final size (custom extent mask maxed in below).
        blured_mask = compose_water_mask(
            pre_mask, blured_mask, sea_level, feather_pixels)
        
        if custom_extent_code:
            blured_mask = numpy.maximum(blured_mask, custom_array)

        if tile.coastal_foam_edge and not (
            blured_mask.max() == 0 or blured_mask.min() == 255
        ):
            masks_width_meters = tile.masks_width
            if isinstance(masks_width_meters, list):
                masks_width_meters = sum(masks_width_meters)
            mask_pixel_size_meters = GEO.webmercator_pixel_size(
                tile.lat + 0.5, tile.mask_zl
            )
            foam_width_pixels = max(
                30, int(masks_width_meters / mask_pixel_size_meters / 2)
            )
            foam_mask = FOAM.apply_coastal_foam_edge(
                blured_mask,
                foam_width_pixels=foam_width_pixels,
                sea_transparency_gray=int(sea_level),
                # Seed from the mask identity so rebuilds are reproducible.
                random_seed=(til_x << 16) ^ til_y,
            )
            if foam_mask is not None:
                blured_mask = foam_mask

        if bathymetry_alpha is not None:
            # Depth-graded water alpha (spec section 4.2), applied last:
            # a maximum can only REVEAL imagery over measured shallows —
            # reefs stay visible beyond masks_width and through the foam
            # restyle — never cut visibility inside the distance fade.
            blured_mask = numpy.maximum(blured_mask, bathymetry_alpha)

        if shallow_water_alpha is not None:
            # Mapped shallow-water fallback (spec section 4.4), same
            # maximum semantics as the measured ramp.
            blured_mask = numpy.maximum(blured_mask, shallow_water_alpha)

        if coarse_alpha is not None:
            # Zero wherever a fine source has data: fine pixels are final.
            blured_mask = numpy.maximum(blured_mask, coarse_alpha)

        if not (blured_mask.max() == 0 or blured_mask.min() == 255):
            mask_im = Image.fromarray(blured_mask)
            mask_im.save(os.path.join(
                dest_dir, FNAMES.legacy_mask(til_x, til_y)))
            del blured_mask
            
            # Distance masks for bathymetry cut-off
            if (tile.distance_masks_too):
                pre_mask = (pre_mask > 0).astype(float) * 2 - 1
                band = 255 / 2**(16 - tile.mask_zl)
                dist_array = skfmm.distance(pre_mask, narrow = band)
                if (isinstance(dist_array, numpy.ma.core.MaskedArray)):
                    dist_array = dist_array.filled(-99999)
                dist_array[pre_mask > 0] = 0
                del(pre_mask)
                dist_array = dist_array[1024 : 4096 + 1024, 1024 : 4096 + 1024]
                dist_array = dist_array * (2**(16 - tile.mask_zl))
                dist_array = numpy.minimum(-numpy.minimum(dist_array, 0), 255)
                dist_array = dist_array.astype(numpy.uint8)
                masks_im = Image.fromarray(dist_array)
                masks_im.save(os.path.join(
                    dest_dir, FNAMES.distance_mask(til_x, til_y)))
                UI.vprint(1, "   Created", FNAMES.legacy_mask(til_x, til_y),
                "and", FNAMES.distance_mask(til_x, til_y))
            else:
                UI.vprint(1, "   Created", FNAMES.legacy_mask(til_x, til_y))
        return 1
    #################################
    
    masks_queue = queue.Queue()
    for key in dico_sea:
        masks_queue.put(key)
    # Squares holding inland water but no sea (#1981): record_water_tris
    # only lists them when the shore feather is on.
    for key in dico_inland:
        if key not in dico_sea:
            masks_queue.put(key)
    dico_progress = {"done": 0, "bar": 1}

    # The step's own slot covers one mask worker; each other one is a
    # machine slot of its own, never more than there are squares, given
    # back after the join (#1225, #2269).  The workers are threads whose
    # numpy/scipy work releases the GIL (measured on +37-009: 59
    # thread-seconds in 6 s of wall), about 0.3 GB each (the masks
    # step's 3.7 GB peak with twelve on +21-087).
    workers = max(1, min(masks_build_slots, masks_queue.qsize()))
    with MACHINE_SLOTS.try_take(workers - 1, gb=MASK_WORKER_GB,
                                what="mask workers") as extra:
        parallel_execute(build_mask, masks_queue, 1 + extra.count,
                         progress=dico_progress)

    UI.progress_bar(1, 100)
    UI.timings_and_bottom_line(timer)
    UI.logprint(
        "Step 2.5 for tile lat=", tile.lat, ", lon=", tile.lon, ": normal exit."
    )
    if not for_imagery:
        UNPATCHED.record_degraded(tile, "masks", degraded)
    # 1 = the step finished: the session records (and later reuses) a step
    # only on ``result == 1`` (#904; a bare return made masks never reusable).
    return 1
################################################################################
    
################################################################################
def select_neighbor_meshes(tile):
    mesh_list = []
    for close_lat in range(tile.lat - 1, tile.lat + 2):
        for close_lon in range(tile.lon - 1, tile.lon + 2):
            close_build_dir = (tile.build_dir if tile.grouped
                else tile.build_dir.replace(
                    FNAMES.tile_dir(tile.lat, tile.lon),
                    FNAMES.tile_dir(close_lat, close_lon),
                )
            )
            close_mesh_file_name = FNAMES.mesh_file(
                close_build_dir, close_lat, close_lon
            )
            if os.path.isfile(close_mesh_file_name):
                mesh_list.append(close_mesh_file_name)
    return mesh_list
################################################################################

################################################################################
def delete_old_masks_in_tile(tile, dest_dir):

    (til_x_min, til_y_min) = GEO.wgs84_to_orthogrid(
        tile.lat + 1, tile.lon, tile.mask_zl)
    (til_x_max, til_y_max) = GEO.wgs84_to_orthogrid(
        tile.lat, tile.lon + 1, tile.mask_zl)

    for til_x in range(til_x_min, til_x_max + 1, 16):
        for til_y in range(til_y_min, til_y_max + 1, 16):
            old_mask = os.path.join(
                dest_dir, FNAMES.legacy_mask(til_x, til_y))
            try:
                os.remove(old_mask)
            except FileNotFoundError:
                # The overwhelmingly common case: this tile square had no
                # mask from a previous run.  Expected, silent.
                pass
            except Exception as e:
                # ANYTHING else surfaces — deliberately ``Exception`` and
                # not ``OSError``: the shared-repo guard refuses with
                # ``SharedRepoWriteBlocked(RuntimeError)``, which an
                # OSError-only arm would turn into a hard crash of the
                # masks step instead of an attributed line (the harness's
                # own ``require_no_swallowed_write_block`` still rc=2s the
                # run — this makes the refusal VISIBLE, it does not hide
                # it).  This used to be a bare
                # ``except: pass``, and on 2026-08-12 it swallowed 16
                # shared-repo write refusals in a row (the guard blocking
                # deletes of everyone's ``Masks/+30+030/+30+031/*.png``):
                # the step read as a clean "-> Deleting existing masks"
                # and the build only failed later, unattributably.  A
                # swallowed refusal must never again look like a clean
                # stage — with O4_MASKS_DIR armed (FNAMES.masks_root) the
                # deletes land on lane-local clones and this never fires.
                UI.lvprint(
                    0,
                    "WARNING: could not delete the existing mask",
                    old_mask, ":", str(e),
                )
################################################################################
    
################################################################################
def _mesh_degree_tile(mesh_file_name):
    """The (lat, lon) degree tile a mesh file's name carries."""
    latlonstr = mesh_file_name.split(".mes")[-2][-7:]
    return (int(latlonstr[0:3]), int(latlonstr[3:7]))


def build_water_pre_mask(til_x, til_y, mesh_list, dico_sea, dico_inland,
                         sea_level, tile):
    (latm0, lonm0) = GEO.gtile_to_wgs84(til_x, til_y, tile.mask_zl)
    (px0, py0) = GEO.wgs84_to_pix(latm0, lonm0, tile.mask_zl)
    px0 -= 1024
    py0 -= 1024
    # 1) We start with a black mask
    mask_im = Image.new("L", (4096 + 2 * 1024, 4096 + 2 * 1024), "black")
    mask_draw = ImageDraw.Draw(mask_im)
    # 2) We fill it with white over the extent of each tile around for 
    # which we had a mesh available
    for mesh_file_name in mesh_list:
        (lathere, lonhere) = _mesh_degree_tile(mesh_file_name)
        (px1, py1) = GEO.wgs84_to_pix(lathere, lonhere, tile.mask_zl)
        (px2, py2) = GEO.wgs84_to_pix(lathere, lonhere + 1, tile.mask_zl)
        (px3, py3) = GEO.wgs84_to_pix(
            lathere + 1, lonhere + 1, tile.mask_zl
        )
        (px4, py4) = GEO.wgs84_to_pix(lathere + 1, lonhere, tile.mask_zl)
        px1 -= px0
        px2 -= px0
        px3 -= px0
        px4 -= px0
        py1 -= py0
        py2 -= py0
        py3 -= py0
        py4 -= py0
        mask_draw.polygon(
            [(px1, py1), (px2, py2), (px3, py3), (px4, py4)], fill="white"
        )
    # 3a)  We overwrite the white part of the mask with grey (ratio_water 
    # dependent) where inland water was detected in the first part above
    if (til_x, til_y) in dico_inland:
        for (lat1, lon1, lat2, lon2, lat3, lon3) in dico_inland[
            (til_x, til_y)
        ]:
            (px1, py1) = GEO.wgs84_to_pix(lat1, lon1, tile.mask_zl)
            (px2, py2) = GEO.wgs84_to_pix(lat2, lon2, tile.mask_zl)
            (px3, py3) = GEO.wgs84_to_pix(lat3, lon3, tile.mask_zl)
            px1 -= px0
            px2 -= px0
            px3 -= px0
            py1 -= py0
            py2 -= py0
            py3 -= py0
            mask_draw.polygon(
                [(px1, py1), (px2, py2), (px3, py3)], fill=sea_level
            )  # int(255*(1-tile.ratio_water)))
    # 3b) We overwrite the white + grey part of the mask with black where 
    # sea water was detected in the first part above
    for (lat1, lon1, lat2, lon2, lat3, lon3) in dico_sea.get(
            (til_x, til_y), ()):
        (px1, py1) = GEO.wgs84_to_pix(lat1, lon1, tile.mask_zl)
        (px2, py2) = GEO.wgs84_to_pix(lat2, lon2, tile.mask_zl)
        (px3, py3) = GEO.wgs84_to_pix(lat3, lon3, tile.mask_zl)
        px1 -= px0
        px2 -= px0
        px3 -= px0
        py1 -= py0
        py2 -= py0
        py3 -= py0
        mask_draw.polygon(
            [(px1, py1), (px2, py2), (px3, py3)], fill="black"
        )
    del mask_draw
    # mask_im=mask_im.convert("L")
    img_array = numpy.array(mask_im, dtype=numpy.uint8)
    return img_array
################################################################################

################################################################################
def build_dem_pre_mask(til_x, til_y, tile):
    (latm0, lonm0) = GEO.gtile_to_wgs84(til_x, til_y, tile.mask_zl)
    (px0, py0) = GEO.wgs84_to_pix(latm0, lonm0, tile.mask_zl)
    px0 -= 1024
    py0 -= 1024
    # computing the part of the mask coming from the DEM:
    (latmax, lonmin) = GEO.pix_to_wgs84(px0, py0, tile.mask_zl)
    (latmin, lonmax) = GEO.pix_to_wgs84(px0 + 6144, py0 + 6144, tile.mask_zl)
    (x03857, y03857) = GEO.geo_to_webm(lonmin, latmax)
    (x13857, y13857) = GEO.geo_to_webm(lonmax, latmin)
    (
        (lonmin, lonmax, latmin, latmax),
        demarr4326,
    ) = tile.dem.super_level_set(
        mask_altitude_above, (lonmin, lonmax, latmin, latmax)
    )
    if demarr4326.any():
        demim4326 = Image.fromarray(
            demarr4326.astype(numpy.uint8) * 255
        )
        del demarr4326
        s_bbox = (lonmin, latmax, lonmax, latmin)
        t_bbox = (x03857, y03857, x13857, y13857)
        demim3857 = IMG.gdalwarp_alternative(
            s_bbox, "4326", demim4326, t_bbox, "3857", (6144, 6144)
        )
        demim3857 = demim3857.filter(
            ImageFilter.GaussianBlur(0.3 * 2 ** (tile.mask_zl - 14))
        )  # slight increase of area
        dem_array = (
            numpy.array(demim3857, dtype=numpy.uint8) > 0
        ).astype(numpy.uint8) * 255
        del demim3857
        del demim4326
    else:
        dem_array = numpy.zeros((6144, 6144), dtype=numpy.uint8)
    return dem_array
################################################################################

################################################################################
def shallow_water_fallback_wanted(tile, dico_sea, coastline_sea_present,
                                  bathymetry_band_vrt, airport_gated_band):
    """Whether the mapped shallow-water fallback should download at all.

    Masks are only ever built for the squares in ``dico_sea``, so a
    landlocked tile (no sea or sea-equivalent water in the mask region,
    ``dico_sea`` empty) must not spend two download round trips on reef
    and tidal-flat queries whose result could never be rasterized.

    ``coastline_sea_present`` sharpens that to MARINE water (owner
    2026-07-18): reefs and tidal flats are tidal features, and a tile
    whose mask squares come only from sea-EQUIVALENT lakes (bit 4, the
    large-lake routing — the Whitehorse lakes around CYXY) has nothing
    they could ever apply to.  Left open, the queries went to the
    regional-extract filter chain (north-admreg + us + us-pacific +
    us/alaska + yukon) and stalled the masks step for ~8 minutes.

    Beyond that, the fallback loads when no measured band covers the
    tile — or alongside an airport-gated band, whose beyond-the-radius
    squares it fills — and only while the fallback setting is on.
    """
    if not dico_sea:
        return False
    if not coastline_sea_present:
        return False
    if bathymetry_band_vrt is not None and not airport_gated_band:
        return False
    return str(getattr(tile, "osm_shallow_water_fallback", True)) == "True"


################################################################################
def _note_skipped(tile, category):
    """A shallow-water category this tile's masks go without (#853):
    ``build_masks`` names it on the tile's BuildDone."""
    try:
        tile.shallow_water_skipped.append(category)
    except AttributeError:
        tile.shallow_water_skipped = [category]


def _shallow_water_square_box(til_x, til_y, zoomlevel):
    """(lat_min, lon_min, lat_max, lon_max) of one mask square padded by
    the shallow-water alpha's edge fade: the area whose polygons
    :func:`build_shallow_water_alpha` draws into that square."""
    (lat_max, lon_min) = GEO.gtile_to_wgs84(til_x, til_y, zoomlevel)
    (lat_min, lon_max) = GEO.gtile_to_wgs84(til_x + 16, til_y + 16,
                                            zoomlevel)
    pad_degrees = 2 * SHALLOW_WATER_EDGE_FADE_M / GEO.lat_to_m
    return (lat_min - pad_degrees, lon_min - pad_degrees,
            lat_max + pad_degrees, lon_max + pad_degrees)


def _shallow_water_query_margins(lat, lon,
                                zoomlevel=SHALLOW_WATER_REACH_ZL):
    """(south, west, north, east) degrees by which the shallow-water
    query box must exceed tile (lat, lon): the padded union of the mask
    squares ``build_masks`` draws for it (the same orthogrid range)."""
    (til_x_min, til_y_min) = GEO.wgs84_to_orthogrid(lat + 1, lon, zoomlevel)
    (til_x_max, til_y_max) = GEO.wgs84_to_orthogrid(lat, lon + 1, zoomlevel)
    (south_edge, west_edge, _n, _e) = _shallow_water_square_box(
        til_x_min, til_y_max, zoomlevel)
    (_s, _w, north_edge, east_edge) = _shallow_water_square_box(
        til_x_max, til_y_min, zoomlevel)
    return (max(0.0, lat - south_edge), max(0.0, lon - west_edge),
            max(0.0, north_edge - lat - 1), max(0.0, east_edge - lon - 1))


def load_shallow_water_polygons(tile):
    """The tile's mapped shallow-water polygons, by category.

    Fallback data source for the depth-graded masks (spec section 4.4):
    coral reefs (``natural=reef`` — Funafuti carries 154 elements) and
    tidal flats (``wetland=tidalflat`` — the Ria Formosa around Faro
    carries 32) are frequently mapped in OpenStreetMap where no open
    bathymetry exists.  Each category keeps its own cached Overpass
    query; a failed category download is skipped loudly, an empty one
    silently.  Returns a list of ``(multipolygon, assumed_depth_m)``
    pairs in tile-relative degree offsets, or ``None`` when nothing is
    mapped.
    """
    categories = []
    for (cached_suffix, queries, assumed_depth_m) in (
        SHALLOW_WATER_CATEGORIES
    ):
        layer = OSM.OSM_layer()
        try:
            if not OSM.OSM_queries_to_OSM_layer(
                list(queries),
                layer,
                tile.lat,
                tile.lon,
                [],
                cached_suffix=cached_suffix,
                cache_schema=SHALLOW_WATER_CACHE_SCHEMA,
                bbox_margin_degrees=_shallow_water_query_margins(
                    tile.lat, tile.lon),
            ):
                UI.lvprint(
                    0,
                    "   WARNING: the",
                    cached_suffix,
                    "download for the shallow-water mask fallback failed;"
                    " that category is skipped.",
                )
                _note_skipped(tile, cached_suffix)
                continue
            area = OSM.OSM_to_MultiPolygon(layer, tile.lat, tile.lon)
        except Exception as error:
            UI.vprint(
                1,
                "   WARNING: shallow-water fallback category",
                cached_suffix,
                "skipped:",
                str(error),
            )
            _note_skipped(tile, cached_suffix)
            continue
        if area.is_empty:
            continue
        polygon_count = len(getattr(area, "geoms", []))
        UI.vprint(
            1,
            "   Shallow-water mask fallback:",
            polygon_count,
            "OpenStreetMap",
            cached_suffix,
            "polygon(s).",
        )
        categories.append((area, assumed_depth_m))
    return categories or None


def build_shallow_water_alpha(til_x, til_y, tile, shallow_water_categories):
    """Rasterize the mapped shallow-water alpha for one mask square.

    Each category's polygons are treated as water of its assumed
    constant depth through the same spline ramp as measured depths —
    deeper categories draw first so shallower ones win on overlap —
    then the whole canvas is softened over
    :data:`SHALLOW_WATER_EDGE_FADE_M` at the polygon edges (the
    drop-off).  Returns a 4096² uint8 array, or ``None`` when no polygon
    touches the square.  Never raises.
    """
    from shapely.geometry import box as shapely_box

    (latm0, lonm0) = GEO.gtile_to_wgs84(til_x, til_y, tile.mask_zl)
    # Tile-relative degree bbox of the square, padded by the edge fade.
    (lat_min, lon_min, lat_max, lon_max) = _shallow_water_square_box(
        til_x, til_y, tile.mask_zl)
    square = shapely_box(lon_min - tile.lon, lat_min - tile.lat,
                         lon_max - tile.lon, lat_max - tile.lat)
    depth_ceiling = max(
        float(getattr(tile, "reef_visibility_depth", 25.0)), 0.01
    )
    top = 255 * BATHYBAND.shallow_water_opacity(tile)
    (px0, py0) = GEO.wgs84_to_pix(latm0, lonm0, tile.mask_zl)
    canvas = Image.new("L", (4096, 4096), "black")
    canvas_draw = ImageDraw.Draw(canvas)
    drawn = False
    # Deeper categories first: on overlap the shallower (brighter) fill
    # painted later wins.
    for (polygons, assumed_depth_m) in sorted(
        shallow_water_categories, key=lambda pair: -pair[1]
    ):
        if not polygons.intersects(square):
            continue
        try:
            local_area = polygons.intersection(square)
        except Exception:
            local_area = polygons.buffer(0).intersection(square)
        if local_area.is_empty:
            continue
        shallowness = max(
            min(1.0 - assumed_depth_m / depth_ceiling, 1.0), 0.0
        )
        fill_alpha = int(
            round(top * shallowness * shallowness * (3 - 2 * shallowness))
        )
        if fill_alpha == 0:
            continue
        geometries = getattr(local_area, "geoms", [local_area])
        rings = []  # (is_hole, ring)
        for geometry in geometries:
            if geometry.geom_type != "Polygon":
                continue
            rings.append((False, geometry.exterior))
            for interior in geometry.interiors:
                rings.append((True, interior))
        for (is_hole, ring) in rings:
            pixel_ring = [
                tuple(
                    numpy.array(
                        GEO.wgs84_to_pix(
                            tile.lat + y, tile.lon + x, tile.mask_zl
                        )
                    )
                    - (px0, py0)
                )
                for (x, y) in zip(*ring.xy)
            ]
            if len(pixel_ring) >= 3:
                canvas_draw.polygon(
                    pixel_ring, fill=0 if is_hole else fill_alpha
                )
                drawn = True
    del canvas_draw
    if not drawn:
        return None
    fade_pixels = SHALLOW_WATER_EDGE_FADE_M / GEO.webmercator_pixel_size(
        tile.lat + 0.5, tile.mask_zl
    )
    canvas = canvas.filter(ImageFilter.GaussianBlur(fade_pixels / 2))
    shallow_water_alpha = numpy.array(canvas, dtype=numpy.uint8)
    if not shallow_water_alpha.any():
        return None
    return shallow_water_alpha


def _feather_alpha_at_coverage_edge(alpha, valid, mask_pixel_size_m):
    """Fade the depth-graded alpha across the band's coverage boundary.

    ``alpha`` (float32, full 6144² pre-mask geometry) is exact inside
    ``valid``; outside, the band has no data and the value is 0.  When
    the data ends while the alpha is still high (an intertidal source
    that stops at the waterline, the band's outer limit over a shallow
    shelf, an airport-radius gate boundary), that boundary is a cliff
    quantized at the band's native pixels.  This blends it out over
    :data:`BATHYMETRY_COVERAGE_FADE_M`:

    * a smooth 0..1 coverage ramp (gaussian of the validity mask,
      0.5 exactly on the boundary) multiplies the whole field, and
    * outside the data the alpha is first extended by normalized
      convolution (nearby measured values averaged), so the fade decays
      from the measured edge value instead of from 0.

    Where the ramp already completed inside the data the feather
    multiplies near-zero values — visually a no-op (Kauai).  Computed
    at 1/4 resolution: the band's native pixels are coarser still, and
    the fade spans dozens of mask pixels.
    """
    from scipy.ndimage import gaussian_filter

    fade_pixels = BATHYMETRY_COVERAGE_FADE_M / mask_pixel_size_m
    decimation = 4
    sigma = max(fade_pixels / 2.0 / decimation, 0.5)
    valid_small = valid[::decimation, ::decimation].astype(numpy.float32)
    alpha_small = alpha[::decimation, ::decimation]
    coverage_ramp = gaussian_filter(valid_small, sigma)
    extended = gaussian_filter(alpha_small, sigma) / numpy.maximum(
        coverage_ramp, 1e-3
    )
    ramp_image = Image.fromarray(
        numpy.clip(numpy.round(coverage_ramp * 255.0), 0, 255).astype(
            numpy.uint8
        )
    ).resize((alpha.shape[1], alpha.shape[0]), Image.BILINEAR)
    extended_image = Image.fromarray(
        numpy.clip(numpy.round(extended), 0, 255).astype(numpy.uint8)
    ).resize((alpha.shape[1], alpha.shape[0]), Image.BILINEAR)
    coverage_ramp = (
        numpy.asarray(ramp_image, dtype=numpy.float32) / 255.0
    )
    filled = numpy.where(
        valid, alpha, numpy.asarray(extended_image, dtype=numpy.float32)
    )
    return filled * coverage_ramp


################################################################################
def build_bathymetry_arrays(til_x, til_y, tile, band_vrt_path):
    """Windowed read of the bathymetry band over one mask square.

    Warps the band VRT to the square's padded web-mercator grid (6144²,
    the pre-mask geometry) and derives two arrays
    (docs/specs/coastal-bathymetry-spec.md section 4.2):

    * ``land_array`` — 6144² uint8, 255 where the band's topo side is at
      or above ``mask_altitude_above`` (joins the land pre-mask before
      the blur), else 0; ``None`` when the square has no such pixel.
    * ``water_alpha`` — 4096² uint8 (final mask geometry), the
      depth-graded imagery visibility ``255 * spline(1 - depth / D)``
      with ``D = tile.reef_visibility_depth``: opaque at the waterline,
      0 at depth ``D`` and beyond (pure X-Plane water — a non-zero floor
      would seam at the band edge); ``None`` when the square has none.
      The ramp extends up to ``mask_altitude_above`` (the intertidal
      strip between the waterline and the land threshold is opaque, not
      a hole), and it is feathered over
      :data:`BATHYMETRY_COVERAGE_FADE_M` across the band's data/nodata
      boundary — sources that stop while the water is still shallow
      (intertidal lidar, a gated or truncated band) fade out instead of
      falling off a pixel-quantized cliff.

    Returns ``(None, None)`` when the square lies outside the band's
    coverage or the warp fails.  Never raises.
    """
    try:
        from osgeo import gdal
    except ImportError:
        return (None, None)
    (latm0, _) = GEO.gtile_to_wgs84(til_x, til_y, tile.mask_zl)
    values = BATHYBAND.read_band_window(
        til_x, til_y, tile.mask_zl, band_vrt_path)
    if values is None:
        return (None, None)
    valid = values > -32000.0
    if not valid.any():
        return (None, None)

    land_array = (
        ((values >= mask_altitude_above) & valid).astype(numpy.uint8) * 255
    )
    spline = BATHYBAND.depth_spline(
        values, getattr(tile, "reef_visibility_depth", 25.0))
    # The ramp reaches up to the land threshold, not just to 0: the
    # intertidal strip is opaque imagery (values above 0 clip to full
    # shallowness), and beyond the threshold the land pre-mask takes
    # over at the same contour — no gap, no cliff.
    water = valid & (values <= mask_altitude_above)
    top = 255.0 * BATHYBAND.shallow_water_opacity(tile)
    alpha = numpy.where(water, top * spline, 0.0).astype(numpy.float32)
    if not valid.all():
        alpha = _feather_alpha_at_coverage_edge(
            alpha, valid, GEO.webmercator_pixel_size(latm0, tile.mask_zl)
        )
    water_alpha = numpy.clip(
        numpy.round(alpha[1024 : 4096 + 1024, 1024 : 4096 + 1024]), 0, 255
    ).astype(numpy.uint8)

    if not land_array.any():
        land_array = None
    if not water_alpha.any():
        water_alpha = None
    return (land_array, water_alpha)
################################################################################

################################################################################
def build_custom_pre_mask(til_x, til_y, sea_level, tile, extent_code):
    custom_mask_array = numpy.zeros((4096, 4096), dtype=numpy.uint8)
    (latm0, lonm0) = GEO.gtile_to_wgs84(til_x, til_y, tile.mask_zl)
    (latm1, lonm1) = GEO.gtile_to_wgs84(til_x + 16, til_y + 16, tile.mask_zl)
    bbox_4326 = (lonm0, latm0, lonm1, latm1)
    masks_im = IMG.has_data(
        bbox_4326,
        extent_code,
        True,
        mask_size=(4096, 4096),
        is_sharp_resize=False,
        is_mask_layer=False,
    )
    if masks_im:
        custom_mask_array = (
            numpy.array(masks_im, dtype=numpy.uint8) * (sea_level / 255)
        ).astype(numpy.uint8)

    return custom_mask_array
################################################################################

################################################################################
#: The orthophoto's opacity over the SEA at the shoreline (1.0 = the
#: historic fully opaque start); the sea fade (``blur_mask``) is scaled by
#: it, so its reach (``masks_width``) is unchanged.  Owner 2026-11-18T13:24Z
#: (0.65 was "too transparent"): about 30 % more opaque at the shore, still
#: fading out to zero.
SEA_SHORE_OPACITY = 0.85


def compose_water_mask(pre_mask, blured_full, sea_level, feather_pixels,
                       crop_margin=1024):
    """Final mask from the pre-mask classes and the blurred fade.

    * LAND pixels (255 in the pre-mask) return to full opacity — the
      blur must never thin them.
    * SEA pixels (0) keep the blurred distance fade, scaled by
      :data:`SEA_SHORE_OPACITY` (the photo starts part-transparent at the
      shoreline and still fades out over ``masks_width``).
    * INLAND-water pixels (the ``sea_level`` grey) get the SHORE
      FEATHER (2026-07-17): opaque at the land shoreline, easing down
      to the constant inland grey over ``feather_pixels``, and FLOORED
      at that grey — the fade can approach the water look but never
      continue toward deep-water transparency inside mapped water.
      The feather profile mirrors sand mode (triangular blur of the
      land indicator, doubled and clipped), so an inland shore reads
      like a narrow beach fade that settles at the ``ratio_water``
      blend instead of at open water.  The feather reaches at most
      25 % of the LOCAL shore-to-shore width (RULINGS 2026-11-09a (12),
      :mod:`O4_Shore_Feather`).  ``feather_pixels <= 0`` keeps the
      historic hard clamp.

    ``pre_mask`` and ``blured_full`` are full pre-mask geometry
    (``crop_margin`` on each side); the returned array is cropped.
    """
    crop = slice(crop_margin, pre_mask.shape[0] - crop_margin)
    land_full = pre_mask == 255
    sea_fade = blured_full[crop, crop]
    sea = (pre_mask == 0)[crop, crop]
    if SEA_SHORE_OPACITY < 1.0 and sea.any():
        # the photo is never fully opaque over the sea: the whole fade is
        # scaled, so it starts at SEA_SHORE_OPACITY at the shoreline and
        # still reaches out masks_width before it is gone (owner
        # 2026-11-17: "some transparency much closer to the shore line,
        # but still extend out the settings distance")
        sea_fade = sea_fade.copy()
        sea_fade[sea] = (sea_fade[sea].astype(numpy.float32)
                         * SEA_SHORE_OPACITY + 0.5).astype(numpy.uint8)
    composed = numpy.maximum(
        land_full[crop, crop].astype(numpy.uint8) * 255, sea_fade)
    inland = ((pre_mask > 0) & ~land_full)[crop, crop]
    if not inland.any():
        return composed
    grey = int(sea_level)
    if feather_pixels <= 0 or grey >= 255:
        composed[inland] = 255
        return composed
    shore_ramp = SHORE.shore_ramp(land_full, crop_margin, feather_pixels)
    feathered = (
        grey + ((255 - grey) * shore_ramp[inland]) // 255
    ).astype(numpy.uint8)
    composed[inland] = numpy.maximum(feathered, grey)
    return composed


def _build_inland_shore_mask(pre_mask, sea_level, feather_pixels,
                            crop_margin=1024):
    """The mask of a square holding inland water and no sea, or ``None``
    when it would add nothing to the constant ``ratio_water`` blend.

    Same compositor as near the coast (:func:`compose_water_mask`): land
    opaque, inland water feathered from the shore down to the grey and
    floored there.  There is no sea, so no blur fade: the pre-mask itself
    stands in for it.  Pixels off every mesh (beyond the tile when no
    neighbour mesh exists) are LAND, as with no mask at all — never the
    0 that would read as open water.  A square with no inland water, or
    with no shore in reach (all lake, every pixel at the grey), keeps the
    constant blend: no mask is written.
    """
    if feather_pixels <= 0:
        return None
    crop = slice(crop_margin, pre_mask.shape[0] - crop_margin)
    inland = (pre_mask > 0) & (pre_mask < 255)
    if not inland[crop, crop].any():
        return None
    composed = compose_water_mask(
        pre_mask, pre_mask, sea_level, feather_pixels, crop_margin)
    if not (composed[inland[crop, crop]] > int(sea_level)).any():
        return None
    composed[pre_mask[crop, crop] == 0] = 255
    return composed


def _inland_depth_mask(til_x, til_y, tile, pre_mask, sea_level,
                       feather_pixels, band_vrt, coarse_fill,
                       crop_margin=1024):
    """The mask of a square holding inland water and no sea, or ``None``:
    :func:`_build_inland_shore_mask` raised by the depth alpha over the
    inland water a source measures (owner 2026-11-24T13:52Z: the same
    depth grading as the sea).  The fine band counts where it reads water
    (spec section 4.3), the coarse source where
    :func:`O4_Bathymetry_Coarse._measured_inland` admits the water body.
    Land is never touched and no square gains a mask from depth alone
    unless the alpha shows above the constant ``ratio_water`` blend."""
    shore = _build_inland_shore_mask(pre_mask, sea_level, feather_pixels,
                                     crop_margin)
    crop = slice(crop_margin, pre_mask.shape[0] - crop_margin)
    inland_full = (pre_mask > 0) & (pre_mask < 255)
    inland = inland_full[crop, crop]
    if not inland.any():
        return shore
    depth = None
    if band_vrt:
        depth = build_bathymetry_arrays(til_x, til_y, tile, band_vrt)[1]
    if coarse_fill is not None:
        coarse = COARSE.square_alpha(
            til_x, til_y, tile, coarse_fill,
            numpy.zeros_like(inland_full), inland_full)
        if coarse is not None:
            depth = coarse if depth is None else numpy.maximum(depth, coarse)
    if depth is None or not (depth[inland] > int(sea_level)).any():
        return shore
    if shore is None:
        shore = numpy.full(inland.shape, 255, dtype=numpy.uint8)
        shore[inland] = int(sea_level)
    shore[inland] = numpy.maximum(shore[inland], depth[inland])
    return shore


################################################################################
def water_type_is_inland(water_bits):
    """Mapped inland water WINS over coastline sea.

    A triangle carrying both the WATER and SEA bits (3) sits inside an
    OpenStreetMap water polygon that the coastline's sea flood also
    reached — the Ria Formosa lagoon behind rings cut at tile edges is
    the canonical case.  The mapper's polygon is the deliberate signal,
    so such triangles take the INLAND treatment (no deep-water fade).
    SEA_EQUIV (bit 4) keeps the sea treatment: that class is itself an
    explicit sea-mask routing (the large-lake rule).
    """
    return bool(water_bits & 1) and not (water_bits & 4)


################################################################################
def _inland_shore_feather_m(tile):
    """The inland shore feather width in metres (0 = hard shoreline)."""
    return float(getattr(tile, "inland_shore_feather_m", 120.0))


################################################################################
def record_water_tris(tile):
    mesh_list = []
    for close_lat in range(tile.lat - 1, tile.lat + 2):
        for close_lon in range(tile.lon - 1, tile.lon + 2):
            close_build_dir = (
                tile.build_dir
                if tile.grouped
                else tile.build_dir.replace(
                    FNAMES.tile_dir(tile.lat, tile.lon),
                    FNAMES.tile_dir(close_lat, close_lon),
                )
            )
            close_mesh_file_name = FNAMES.mesh_file(
                close_build_dir, close_lat, close_lon
            )
            if os.path.isfile(close_mesh_file_name):
                mesh_list.append(close_mesh_file_name)
    ####################
    dico_sea = {}
    dico_inland = {}
    feather_everywhere = _inland_shore_feather_m(tile) > 0
    # Whether any recorded triangle carries the coastline-flood SEA bit
    # (bit 2) as its ruling class.  Sea-EQUIVALENT lakes (bit 4, the
    # large-lake mask routing) fill dico_sea without setting this: they
    # get mask squares but are not marine water, and marine-only
    # consumers (the reef/tidal-flat shallow-water fallback) gate on it.
    coastline_sea_present = False
    ####################
    [til_x_min, til_y_min] = GEO.wgs84_to_orthogrid(
        tile.lat + 1, tile.lon, tile.mask_zl
    )
    [til_x_max, til_y_max] = GEO.wgs84_to_orthogrid(
        tile.lat, tile.lon + 1, tile.mask_zl
    )
    bounds = (til_x_min, til_y_min, til_x_max, til_y_max)
    for (mesh_number, mesh_file_name) in enumerate(mesh_list):
        try:
            mesh = MESH_IO.read_mesh(mesh_file_name)
            UI.vprint(1, "   * ", mesh_file_name)
        except OSError:
            UI.lvprint(
                1, "Mesh file ", mesh_file_name, " could not be read. Skipped."
            )
            continue
        UI.progress_bar(1, int(50 * mesh_number / len(mesh_list)))
        if UI.red_flag:
            UI.exit_message_and_bottom_line()
            return 0
        has_water = 7 if mesh.version >= 1.3 else 3
        water_bits = mesh.attributes & has_water
        # water_type_is_inland, per triangle.
        inland = ((water_bits & 1) != 0) & ((water_bits & 4) == 0)
        UI.vprint(
            2,
            " Attribution process of masks buffers to water triangles for "
            + str(mesh_file_name)
            + ".",
        )
        sea_rows = numpy.flatnonzero(
            (water_bits != 0) & ~(inland & (not tile.use_masks_for_inland)))
        (kept, groups) = WATER_SQUARES.water_tris_by_square(
            mesh.coords, mesh.triangles, sea_rows, tile.mask_zl, bounds)
        if numpy.any(((water_bits[kept] & 2) != 0) & ~inland[kept]):
            coastline_sea_present = True
        for (key, tris) in groups:
            dico_sea.setdefault(key, []).extend(tris)
        if not tile.use_masks_for_inland:
            UI.vprint(2, "   Taking care of inland water near shoreline")
            # With the shore feather on (#1981) every square holding
            # inland water gets it, sea or no sea; with it off an
            # inland tri only greys a square the sea already masks.
            (_kept, groups) = WATER_SQUARES.water_tris_by_square(
                mesh.coords, mesh.triangles, numpy.flatnonzero(inland),
                tile.mask_zl, bounds)
            for (key, tris) in groups:
                if feather_everywhere or key in dico_sea:
                    dico_inland.setdefault(key, []).extend(tris)

    return (dico_sea, dico_inland, coastline_sea_present)
################################################################################
        
################################################################################
def triangular_blur_along_axis(img_array, width, axis, lines_per_chunk=512):
    """Blur every line of ``img_array`` along ``axis`` with the triangular
    kernel [1, 2, .., width, .., 2, 1] / width**2, zero padding at the array
    boundary, floor-truncated to uint8 — the same output the legacy per-row
    ``numpy.convolve(line, kernel, "same")`` assignment produced, computed
    in O(n) per line instead of O(n * width).

    A triangular kernel is a box kernel convolved with itself, so two
    running-mean passes (``uniform_filter1d``) replace the convolution.
    The input is zero-padded by ``width`` along the filtered axis so the
    second pass sees the first pass's true out-of-bounds values (matching
    the one-shot convolution near the boundary); for even ``width`` the two
    passes use origins 0 and -1, whose half-sample offsets cancel.
    Lines are processed in chunks to bound the float64 working set."""
    output = numpy.empty(img_array.shape, dtype=numpy.uint8)
    second_pass_origin = -1 if width % 2 == 0 else 0
    padding = [(0, 0), (0, 0)]
    padding[axis] = (width, width)
    unpad = [slice(None), slice(None)]
    unpad[axis] = slice(width, -width)
    line_count = img_array.shape[1 - axis]
    for start in range(0, line_count, lines_per_chunk):
        chunk = [slice(None), slice(None)]
        chunk[1 - axis] = slice(start, start + lines_per_chunk)
        block = numpy.pad(
            img_array[tuple(chunk)].astype(numpy.float64), padding)
        block = uniform_filter1d(
            block, width, axis=axis, mode="constant", origin=0)
        block = uniform_filter1d(
            block, width, axis=axis, mode="constant",
            origin=second_pass_origin)
        output[tuple(chunk)] = block[tuple(unpad)]
    return output


def blur_mask(img_array, tile, sea_level):
    ##########################################
    def transition_profile(ratio, ttype):
        if ttype == "spline":
            return 3 * ratio ** 2 - 2 * ratio ** 3
        elif ttype == "linear":
            return ratio
        elif ttype == "parabolic":
            return 2 * ratio - ratio ** 2
    ##########################################
    pxscal = GEO.webmercator_pixel_size(tile.lat + 0.5, tile.mask_zl)
    if tile.masking_mode == "sand":
        blur_width = int(tile.masks_width / pxscal)
    elif tile.masking_mode == "rocks":
        blur_width = tile.masks_width / (2 * pxscal)
    elif tile.masking_mode == "3steps":
        blur_width = [L / pxscal for L in tile.masks_width]
    # Sand mode
    if tile.masking_mode == "sand" and blur_width:
        # convolution with a hat function (separable: rows then columns,
        # uint8 truncation between the two axes as in the original)
        b_img_array = triangular_blur_along_axis(img_array, blur_width, axis=1)
        b_img_array = triangular_blur_along_axis(b_img_array, blur_width, axis=0)
        b_img_array = 2 * numpy.minimum(b_img_array, 127)
        b_img_array = numpy.array(b_img_array, dtype=numpy.uint8)
    # Rocks mode
    elif tile.masking_mode == "rocks" and blur_width:
        # slight increase of the mask, then gaussian blur, nonlinear map and
        # a tiny bit of smoothing again on a short scale along the shore
        b_img_array = (
            numpy.array(
                Image.fromarray(img_array)
                .convert("L")
                .filter(ImageFilter.GaussianBlur(blur_width / 1.7)),
                dtype=numpy.uint8,
            )
            > 0
        ).astype(numpy.uint8) * 255
        # blur it
        b_img_array = numpy.array(
            Image.fromarray(b_img_array)
            .convert("L")
            .filter(ImageFilter.GaussianBlur(blur_width)),
            dtype=numpy.uint8,
        )
        # nonlinear transform to make the transition quicker at the shore 
        # (gaussian is too flat)
        gamma = 2.5
        b_img_array = (
            (
                (
                    numpy.tan(
                        (b_img_array.astype(numpy.float32) - 127.5)
                        / 128
                        * atan(3)
                    )
                    - numpy.tan(-127.5 / 128 * atan(3))
                )
                * 254
                / (2 * numpy.tan(127.5 / 128 * atan(3)))
            )
            ** gamma
            / (255 ** (gamma - 1))
        ).astype(numpy.uint8)
        # still some slight smoothing at the shore
        b_img_array = numpy.maximum(
            b_img_array,
            numpy.array(
                Image.fromarray(img_array)
                .convert("L")
                .filter(ImageFilter.GaussianBlur(2 ** (tile.mask_zl - 14))),
                dtype=numpy.uint8,
            ),
        )
    # 3 steps
    elif tile.masking_mode == "3steps":
        # why trying something so complicated...
        transin = blur_width[0]
        midzone = blur_width[1]
        transout = blur_width[2]
        shore_level = 255
        b_img_array = b_mask_array = numpy.array(img_array)
        # First the transition at the shore
        # We go from shore_level to sea_level in transin meters
        stepsin = int(transin / 3)
        for i in range(stepsin):
            value = shore_level + transition_profile(
                (i + 1) / stepsin, "parabolic"
            ) * (sea_level - shore_level)
            b_mask_array = (
                numpy.array(
                    Image.fromarray(b_mask_array)
                    .convert("L")
                    .filter(ImageFilter.GaussianBlur(1)),
                    dtype=numpy.uint8,
                )
                > 0
            ).astype(numpy.uint8) * 255
            b_img_array[(b_img_array == 0) * (b_mask_array != 0)] = value
            UI.vprint(2, value)
        # Next the intermediate zone at constant transparency
        sea_b_radius = midzone / 3
        sea_b_radius_buffered = (midzone + transout) / 3
        b_mask_array = (
            numpy.array(
                Image.fromarray(b_mask_array)
                .convert("L")
                .filter(ImageFilter.GaussianBlur(sea_b_radius_buffered)),
                dtype=numpy.uint8,
            )
            > 0
        ).astype(numpy.uint8) * 255
        b_mask_array = (
            numpy.array(
                Image.fromarray(b_mask_array)
                .convert("L")
                .filter(
                    ImageFilter.GaussianBlur(
                        sea_b_radius_buffered - sea_b_radius
                    )
                ),
                dtype=numpy.uint8,
            )
            == 255
        ).astype(numpy.uint8) * 255
        b_img_array[(b_img_array == 0) * (b_mask_array != 0)] = sea_level
        # Finally the transition to the X-Plane sea
        # We go from sea_level to 0 in transout meters
        stepsout = int(transout / 3)
        for i in range(stepsout):
            value = sea_level * (
                1 - transition_profile((i + 1) / stepsout, "linear")
            )
            b_mask_array = (
                numpy.array(
                    Image.fromarray(b_mask_array)
                    .convert("L")
                    .filter(ImageFilter.GaussianBlur(1)),
                    dtype=numpy.uint8,
                )
                > 0
            ).astype(numpy.uint8) * 255
            b_img_array[(b_img_array == 0) * (b_mask_array != 0)] = value
            UI.vprint(2, value)
        # To smoothen the thresolding introduced above we do a global short 
        # extent gaussian blur
        b_img_array = numpy.array(
            Image.fromarray(b_img_array)
            .convert("L")
            .filter(ImageFilter.GaussianBlur(2)),
            dtype=numpy.uint8,
        )
    else:
        # Just a (futile) copy
        b_img_array = numpy.array(img_array)

    return b_img_array
################################################################################

################################################################################
def triangulation_to_image(name, pixel_size, grid_size_or_bbox):
    f_node = open(name + ".1.node", "r")
    nbr_pt = int(f_node.readline().split()[0])
    vertices = numpy.zeros(2 * nbr_pt)
    for i in range(0, nbr_pt):
        # Triangle .node files have the node number in front
        vertices[2 * i : 2 * i + 2] = [
            float(x) for x in f_node.readline().split()[1:3]
        ]
    f_node.close()
    xmin = vertices[::2].min()
    xmax = vertices[::2].max()
    ymin = vertices[1::2].min()
    ymax = vertices[1::2].max()
    if isinstance(grid_size_or_bbox, tuple):  # bbox
        bbox = grid_size_or_bbox
        (xmin, ymin, xmax, ymax) = bbox
    else:  # float
        grid_size = grid_size_or_bbox
        xmin = floor((xmin - grid_size) / grid_size) * grid_size
        xmax = ceil((xmax + grid_size) / grid_size) * grid_size
        ymin = floor((ymin - grid_size) / grid_size) * grid_size
        ymax = ceil((ymax + grid_size) / grid_size) * grid_size
    mask_im = Image.new(
        "1", (int((xmax - xmin) / pixel_size), int((ymax - ymin) / pixel_size))
    )
    mask_draw = ImageDraw.Draw(mask_im)
    f_ele = open(name + ".1.ele", "r")
    nbr_tri = int(f_ele.readline().split()[0])
    for i in range(nbr_tri):
        (n1, n2, n3, tritype) = [
            int(x) - 1 for x in f_ele.readline().split()[1:5]
        ]
        tritype += 1
        if not tritype:
            continue
        (x1, y1) = vertices[2 * n1 : 2 * n1 + 2]
        (x2, y2) = vertices[2 * n2 : 2 * n2 + 2]
        (x3, y3) = vertices[2 * n3 : 2 * n3 + 2]
        (px1, py1) = [
            round((x1 - xmin) / pixel_size),
            round((y1 - ymin) / pixel_size),
        ]
        (px2, py2) = [
            round((x2 - xmin) / pixel_size),
            round((y2 - ymin) / pixel_size),
        ]
        (px3, py3) = [
            round((x3 - xmin) / pixel_size),
            round((y3 - ymin) / pixel_size),
        ]
        try:
            mask_draw.polygon(
                [(px1, py1), (px2, py2), (px3, py3)], fill="white"
            )
        except:
            pass
    f_ele.close()
    return ((xmin, ymin, xmax, ymax), ImageOps.flip(mask_im).convert("L"))


################################################################################

if __name__ == "__main__":
    UI.log = False
    UI.verbosity = 2
    Syntax = (
        'Syntax :\n',
        '--------\n',
        '(PYTHON) extent_code  pixel_size buffer_size blur_size [OSM query] [EPSG code] [bbox_or_grid_size]\n',
        'All three sizes in meters, buffer_size can be negative too.\n',
        'If OSM query is not used, data must be cached in an ',
        'extent_code.osm.bz2 file. EPSG code defaults to 4326, if it is used ',
        'the OSM query needs to be used too.\n\n',
        'Example :(from a subdirectory of Extents)\n',
        '---------\n',
        'python3 ../../src/O4_Mask_Utils.py Suisse  20 0 400 rel["admin_level"="2"]["name:fr"="Suisse"]'
    )
    nargs = len(sys.argv)
    if not nargs in (5, 6, 7, 8):
        print(Syntax)
        sys.exit(1)
    name = sys.argv[1]
    cached_file_name = name + ".osm.bz2"
    if nargs == 5 and not os.path.exists(cached_file_name):
        print(Syntax)
        sys.exit(1)
    if nargs in (6, 7, 8):
        query_tmp = sys.argv[5]
        query = ""
        for char in query_tmp:
            if char == "[":
                query += '["'
            elif char == "]":
                query += '"]'
            elif char in ["=", "~"]:
                query += '"' + char + '"'
            else:
                query += char
    else:
        query = None
    if nargs in (7, 8):
        epsg_code = sys.argv[6]
    else:
        epsg_code = "4326"
    if nargs == 8:
        grid_size_or_bbox = eval(sys.argv[7])
    else:
        grid_size_or_bbox = 0.02 if epsg_code == "4326" else 2000
    pixel_size = float(sys.argv[2])
    buffer_width = float(sys.argv[3]) / pixel_size
    mask_width = int(int(sys.argv[4]) / pixel_size)
    pixel_size = (
        pixel_size / 111120 if epsg_code == "4326" else pixel_size
    )  # assuming meters if not degrees
    vector_map = VECT.Vector_Map()
    osm_layer = OSM.OSM_layer()
    if not os.path.exists(cached_file_name):
        print("OSM query...")
        if not OSM.OSM_query_to_OSM_layer(
            query, "", osm_layer, "all", cached_file_name=cached_file_name
        ):
            print("OSM query failed. Exiting.")
            del vector_map
            time.sleep(1)
            sys.exit(0)
    else:
        print("Recycling OSM file...")
        osm_layer.update_dicosm(cached_file_name, None)
    print("Transform to multipolygon...")
    multipolygon_area = OSM.OSM_to_MultiPolygon(osm_layer, 0, 0)
    del osm_layer
    if not multipolygon_area.area:
        # try: os.remove(cached_file_name)
        # except: pass
        print(
            "Humm... an empty response. ",
            "Are you sure about the exact OSM tag for your region ?"
        )
        print("Exiting with no extent created.")
        del vector_map
        time.sleep(1)
        sys.exit(0)
    if epsg_code != "4326":
        name += "_" + epsg_code
        print("Changing coordinates to match EPSG code")
        import shapely.ops

        reprojection = GEO.transformer(4326, int(epsg_code))
        multipolygon_area = shapely.ops.transform(
            reprojection, multipolygon_area
        )

    vector_map.encode_MultiPolygon(
        multipolygon_area, VECT.dummy_alt, "WATER", check=True, cut=False
    )
    vector_map.write_node_file(name + ".node")
    vector_map.write_poly_file(name + ".poly")
    print("Triangulate...")
    TRIANGLE_RUN.triangulate(name, os.path.join(os.path.dirname(sys.argv[0]), ".."))
    ((xmin, ymin, xmax, ymax), mask_im) = triangulation_to_image(
        name, pixel_size, grid_size_or_bbox
    )
    print("Mask size : ", mask_im.size, "pixels.")
    buffer = ""
    try:
        f = open(name + ".ext", "r", encoding="utf-8", errors="replace")
        for line in f.readlines():
            if ("#" not in line) or query:
                continue
            if "Initially" not in line:
                buffer += "# Initially c" + line[3:]
            else:
                buffer += line
        f.close()
    except:
        pass
    buffer += "# Created with : " + " ".join(sys.argv) + "\n"
    buffer += (
        "mask_bounds="
        + str(xmin)
        + ","
        + str(ymin)
        + ","
        + str(xmax)
        + ","
        + str(ymax)
        + "\n"
    )
    f = open(name + ".ext", "w", encoding="utf-8", newline="\n")
    f.write(buffer)
    f.close()
    if buffer_width:
        UI.vprint(1, "Buffer of the mask...")
        mask_im = mask_im.filter(ImageFilter.GaussianBlur(buffer_width / 4))
        if buffer_width > 0:
            mask_im = Image.fromarray(
                (numpy.array(mask_im, dtype=numpy.uint8) > 0).astype(
                    numpy.uint8
                )
                * 255
            )
        else:  # buffer width can be negative
            mask_im = Image.fromarray(
                (numpy.array(mask_im, dtype=numpy.uint8) == 255).astype(
                    numpy.uint8
                )
                * 255
            )
    if mask_width:
        mask_width += 1
        UI.vprint(1, "Blur of the mask...")
        img_array = numpy.array(mask_im, dtype=numpy.uint8)
        kernel = numpy.ones(int(mask_width)) / int(mask_width)
        kernel = numpy.array(range(1, 2 * mask_width))
        kernel[mask_width:] = range(mask_width - 1, 0, -1)
        kernel = kernel / mask_width ** 2
        for i in range(0, len(img_array)):
            img_array[i] = numpy.convolve(img_array[i], kernel, "same")
        img_array = img_array.transpose()
        for i in range(0, len(img_array)):
            img_array[i] = numpy.convolve(img_array[i], kernel, "same")
        img_array = img_array.transpose()
        img_array[img_array >= 128] = 255
        img_array[img_array < 128] *= 2
        img_array = numpy.array(img_array, dtype=numpy.uint8)
        mask_im = Image.fromarray(img_array)
    mask_im.save(name + ".png")
    for f in [
        name + ".poly",
        name + ".node",
        name + ".1.node",
        name + ".1.ele",
    ]:
        try:
            os.remove(f)
        except:
            pass
    print("Done!")
################################################################################
