import array
import hashlib
import io
import os
import pickle
import shutil
import struct
import subprocess
from collections import Counter, defaultdict
from math import ceil, floor

import numpy
import O4_Airport_Approach_Cover as COVER
import O4_Airport_Boundary_Zoom as BOUNDARY_ZL
import O4_Airport_Fade_Masks as FADE
import O4_Bathymetry as BATHY
import O4_Cliff_DSF as CLIFF
import O4_DDS_File as DDS
import O4_DDS_Tiers as TIERS
import O4_Default_Terrain_Map as DEFTER
import O4_DEM_Utils as DEM
import O4_DSF_Land_Pass as LANDPASS
import O4_DSF_Pools as POOLS
import O4_DSF_Wall_Pools as WALLS
import O4_File_Names as FNAMES
import O4_Geo_Utils as GEO
import O4_Geo_Arrays as GEO_ARRAYS
import O4_Imagery_Placeholder as PLACEHOLDER
import O4_Mask_Utils as MASK
import O4_Mesh_Utils as MESH
import O4_Overlay_Utils as OVL
import O4_Step_Overlap as OVERLAP
import O4_Tile_Build_Log as TILELOG
import O4_Tile_Staging as STAGING
import O4_UI_Utils as UI
from PIL import Image, ImageDraw

quad_init_level = 3
quad_capacity_high = 50000
quad_capacity_low = 35000

# For Laminar test suite
use_test_texture = False

################################################################################
def _patch_triangle_commands(indices, opcode, words_per_cmd):
    """CMDS PATCH TRIANGLE runs: (opcode, count, count coords) per command.

    ``indices`` is a 1-D numpy.uint16 array; ``words_per_cmd`` is 255
    (in-pool, count = words) or 510 (cross-pool, count = pairs).
    Byte-identical to the historical per-word struct.pack loop."""
    n = int(indices.size)
    full = n // words_per_cmd
    parts = []
    if full:
        body = (
            indices[: full * words_per_cmd]
            .astype("<u2", copy=False)
            .view(numpy.uint8)
            .reshape(full, 2 * words_per_cmd)
        )
        rows = numpy.empty((full, 2 + 2 * words_per_cmd), numpy.uint8)
        rows[:, 0] = opcode
        rows[:, 1] = 255
        rows[:, 2:] = body
        parts.append(rows.tobytes())
    rem = n - full * words_per_cmd
    count = rem if words_per_cmd == 255 else rem // 2
    if count:
        payload_words = count if words_per_cmd == 255 else 2 * count
        start = full * words_per_cmd
        parts.append(bytes((opcode, count)))
        parts.append(
            indices[start : start + payload_words]
            .astype("<u2", copy=False)
            .tobytes()
        )
    return b"".join(parts)


# The quadtree address of a tile-relative coordinate, one bit per level.
# A pool at quadtree level L stores each vertex as the 16 bits that FOLLOW
# its L-bit key (``bits[L : L + 16]``), so the address must carry at least
# ``QUAD_MAX_LEVEL + 16`` bits.  It carried 24 until 2026-09-27 (#18): any
# pool deeper than level 8 then read fewer than 16 bits and wrote them as
# the LOW bits of a 16-bit fraction, pulling every vertex toward its cell's
# south-west corner by 2**(L-8) — at NLWF (a 1.47 M-triangle island mesh,
# 532 k nodes in level-14 pools) 60 % of the airport's DSF vertices sat in
# the lowest 1/64 of their cell, median 3.0 m off the mesh, and the folded
# triangles were the ridge across the runway and the terraced threshold
# bars the owner read in the sim.  Every level <= 8 address is a prefix of
# the longer one, so shallow tiles encode byte-identically.
QUAD_MAX_LEVEL = 14
QQUAD_BITS = 32
assert QUAD_MAX_LEVEL + 16 <= QQUAD_BITS
_QQUAD_FORMAT = "0%db" % QQUAD_BITS


def float2qquad(x):
    """The ``QQUAD_BITS``-digit binary quadtree address of a tile-relative
    coordinate ``x`` (the digits ``numpy.binary_repr(...).zfill`` wrote,
    through ``format``: it is called twice per mesh node)."""
    if x >= 1:
        return "1" * QQUAD_BITS
    return format(int((1 << QQUAD_BITS) * x), _QQUAD_FORMAT)


def pool_icoord(qquad, level):
    """The 16-bit in-pool coordinate of a quadtree address at ``level``."""
    return int(qquad[level : level + 16], 2)


################################################################################

################################################################################
class QuadTree(dict):
    class Bucket(dict):
        def __init__(self):
            self["size"] = 0
            self["idx_nodes"] = set()

    def __init__(self, level, bucket_size):
        self.bucket_size = bucket_size
        if level == 0:
            self[("", "")] = self.Bucket()
        else:
            for i in range(2 ** level):
                for j in range(2 ** level):
                    key = (
                        numpy.binary_repr(i).zfill(level),
                        numpy.binary_repr(j).zfill(level),
                    )
                    self[key] = self.Bucket()
        self.nodes = {}
        self.levels = {}
        self.last_node = 0

    def split_bucket(self, key):
        level = len(key[0]) + 1
        self[(key[0] + "0", key[1] + "0")] = self.Bucket()
        self[(key[0] + "0", key[1] + "1")] = self.Bucket()
        self[(key[0] + "1", key[1] + "0")] = self.Bucket()
        self[(key[0] + "1", key[1] + "1")] = self.Bucket()
        for idx in self[key]["idx_nodes"]:
            new_key = (self.nodes[idx][0][:level], self.nodes[idx][1][:level])
            self[new_key]["idx_nodes"].add(idx)
            self[new_key]["size"] += 1
            self.levels[idx] += 1
        del self[key]

    def insert(self, bx, by, level):
        while True:
            key = (bx[:level], by[:level])
            if key in self:
                break
            level += 1
        # Complex meshes can cause level to exceed 14, so we cap it
        if self[key]["size"] < self.bucket_size or level >= QUAD_MAX_LEVEL:
            self[key]["idx_nodes"].add(self.last_node)
            self[key]["size"] += 1
            self.nodes[self.last_node] = (bx, by)
            self.levels[self.last_node] = level
            self.last_node += 1
        else:
            self.split_bucket(key)
            self.insert(bx, by, level + 1)

    def refine(self, nodes, level):
        """Split the bucket of every node of ``nodes`` down to ``level``."""
        for idx in nodes:
            (bx, by) = self.nodes[idx]
            for depth in range(self.levels[idx], level):
                self.split_bucket((bx[:depth], by[:depth]))

    def clean(self):
        for key in list(self.keys()):
            if not self[key]["size"]:
                del self[key]

    def statistics(self):
        lengths = numpy.array([self[key]["size"] for key in self])
        depths = numpy.array([len(key[0]) for key in self])
        UI.vprint(2, "     Number of buckets:", len(lengths))
        UI.vprint(
            2,
            "     Average depth:",
            depths.mean(),
            ", Average bucket size:",
            lengths.mean(),
        )
        UI.vprint(2, "     Largest depth:", numpy.max(depths))


################################################################################

################################################################################
def zone_list_to_ortho_dico(tile):
    # tile.zone_list is a list of 3-uples of the form
    # ([(lat0,lat0), ... ,(latN,lonN)], zoomlevel, provider_code)
    # where higher lines have priority over lower ones.
    masks_im = Image.new("L", (4096, 4096), "black")
    masks_draw = ImageDraw.Draw(masks_im)
    airport_array = numpy.zeros((4096, 4096), dtype=numpy.bool_)
    if tile.cover_airports_with_highres in ("True", "ICAO"):
        UI.vprint(1, "-> Checking airport locations for upgraded zoomlevel.")
        try:
            f = open(FNAMES.apt_file(tile), "rb")
            dico_airports = pickle.load(f)
            f.close()
        except:
            UI.vprint(
                1,
                "   WARNING: File",
                FNAMES.apt_file(tile),
                "is missing (erased after Step 1?), cannot check airport info ",
                "for upgraded zoomlevel.",
            )
            dico_airports = {}
        if tile.cover_airports_with_highres == "ICAO":
            airports_list = [
                airport
                for airport in dico_airports
                if dico_airports[airport]["key_type"] == "icao"
            ]
        else:
            airports_list = dico_airports.keys()
        # #1990: the cover_zl squares meeting each airport's boundary
        # (+ cover_extent) and its runway-end approach corridors
        for (til_x, til_y) in COVER.tile_cover_squares(
            tile, dico_airports, airports_list
        ):
            (xmin, ymin, xmax, ymax) = COVER.square_bounds(
                til_x, til_y, tile.cover_zl, tile.lat, tile.lon
            )
            xmin = max(0, xmin)
            xmax = min(1, xmax)
            ymin = max(0, ymin)
            ymax = min(1, ymax)
            # mark to airport_array
            colmin = round(xmin * 4095)
            colmax = round(xmax * 4095)
            rowmax = round((1 - ymin) * 4095)
            rowmin = round((1 - ymax) * 4095)
            airport_array[rowmin : rowmax + 1, colmin : colmax + 1] = 1
        # #2107: inside each boundary, the finest level the provider has
        boundary_zl = BOUNDARY_ZL.boundary_blocks(
            tile, dico_airports, airports_list)
    else:
        boundary_zl = {}
    dico_customzl = {}
    boundary_textures = set()
    dico_tmp = {}
    til_x_min, til_y_min = GEO.wgs84_to_orthogrid(
        tile.lat + 1, tile.lon, tile.mesh_zl
    )
    til_x_max, til_y_max = GEO.wgs84_to_orthogrid(
        tile.lat, tile.lon + 1, tile.mesh_zl
    )
    i = 1
    base_zone = (
        [
            tile.lat,
            tile.lon,
            tile.lat,
            tile.lon + 1,
            tile.lat + 1,
            tile.lon + 1,
            tile.lat + 1,
            tile.lon,
            tile.lat,
            tile.lon,
        ],
        tile.default_zl,
        tile.default_website,
    )
    for region in [base_zone] + tile.zone_list[::-1]:
        dico_tmp[i] = (region[1], region[2])
        pol = [
            (round((x - tile.lon) * 4095), round((tile.lat + 1 - y) * 4095))
            for (x, y) in zip(region[0][1::2], region[0][::2])
        ]
        masks_draw.polygon(pol, fill=i)
        i += 1
    for til_x in range(til_x_min, til_x_max + 1, 16):
        for til_y in range(til_y_min, til_y_max + 1, 16):
            (latp, lonp) = GEO.gtile_to_wgs84(
                til_x + 8, til_y + 8, tile.mesh_zl
            )
            lonp = max(min(lonp, tile.lon + 1), tile.lon)
            latp = max(min(latp, tile.lat + 1), tile.lat)
            x = round((lonp - tile.lon) * 4095)
            y = round((tile.lat + 1 - latp) * 4095)
            (zoomlevel, provider_code) = dico_tmp[masks_im.getpixel((x, y))]
            if airport_array[y, x]:
                zoomlevel = max(zoomlevel, tile.cover_zl)
            inside = (provider_code == tile.default_website
                      and boundary_zl.get((til_x, til_y), 0) > zoomlevel)
            if inside:
                zoomlevel = boundary_zl[(til_x, til_y)]
            til_x_text = 16 * (
                int(til_x / 2 ** (tile.mesh_zl - zoomlevel)) // 16
            )
            til_y_text = 16 * (
                int(til_y / 2 ** (tile.mesh_zl - zoomlevel)) // 16
            )
            dico_customzl[(til_x, til_y)] = (
                til_x_text,
                til_y_text,
                zoomlevel,
                provider_code,
            )
            if inside:
                boundary_textures.add(FNAMES.dds_file_name_from_attributes(
                    til_x_text, til_y_text, zoomlevel, provider_code))
    # the imagery record carries them: on demand, made low-res last
    tile.airport_boundary_textures = sorted(boundary_textures)
    if tile.cover_airports_with_highres == "Existing":
        # what we find in the texture folder of the existing tile
        for f in os.listdir(os.path.join(tile.build_dir, "textures")):
            if f[-4:] != ".dds" or DDS.is_partial_name(f):
                continue
            items = f.split("_")
            (til_y_text, til_x_text) = [int(x) for x in items[:2]]
            zoomlevel = int(items[-1][-6:-4])
            provider_code = "_".join(items[2:])[:-6]
            for til_x in range(
                til_x_text * 2 ** (tile.mesh_zl - zoomlevel),
                (til_x_text + 16) * 2 ** (tile.mesh_zl - zoomlevel),
            ):
                for til_y in range(
                    til_y_text * 2 ** (tile.mesh_zl - zoomlevel),
                    (til_y_text + 16) * 2 ** (tile.mesh_zl - zoomlevel),
                ):
                    if ((til_x, til_y) not in dico_customzl) or dico_customzl[
                        (til_x, til_y)
                    ][2] <= zoomlevel:
                        dico_customzl[(til_x, til_y)] = (
                            til_x_text,
                            til_y_text,
                            zoomlevel,
                            provider_code,
                        )
    return dico_customzl
################################################################################

################################################################################
def create_terrain_file(
    tile,
    texture_file_name,
    til_x_left,
    til_y_top,
    zoomlevel,
    provider_code,
    tri_type,
    is_overlay,
    fade_mask_name=None,
    mask_border=False,
):
    """``mask_border`` (inland water only): reference the tile mask as
    the BORDER_TEX instead of the constant ``water_transition`` blend —
    the inland shore feather (mask floored at the ``ratio_water`` grey)
    then softens shorelines exactly like the masked sea overlay."""

    # A build in progress writes beside the live folder (#598).
    terrain_dir = STAGING.terrain_dir(tile)
    os.makedirs(terrain_dir, exist_ok=True)

    suffix = "_water" if tri_type == 1 else "_sea" if tri_type == 2 else ""
    if is_overlay:
        suffix += "_overlay"
    ter_file_name = texture_file_name[:-4] + suffix + ".ter"

    if use_test_texture:
        texture_file_name = "test_texture.dds"

    with open(os.path.join(terrain_dir, ter_file_name), "w",
              encoding="utf-8", newline="\n") as f:

        f.write("A\n800\nTERRAIN\n\n")

        [lat_med, lon_med] = GEO.gtile_to_wgs84(
            til_x_left + 8, til_y_top + 8, zoomlevel
        )
        texture_approx_size = int(
            GEO.webmercator_pixel_size(lat_med, zoomlevel) * 4096
        )
        f.write(
            "LOAD_CENTER "
            + "{:.5f}".format(lat_med)
            + " "
            + "{:.5f}".format(lon_med)
            + " "
            + str(texture_approx_size)
            + " 4096\n"
        )

        f.write("BASE_TEX_NOWRAP ../textures/" + texture_file_name + "\n")

        if fade_mask_name is not None:
            # airport_ortho overlay land terrain (texture-mode feature): the
            # orthophoto is drawn above the physical default terrain and faded
            # in through a grayscale border mask georeferenced exactly like the
            # ortho tile (so the mask uses the ortho's texture coordinates).
            f.write(
                "LOAD_CENTER_BORDER "
                + "{:.5f}".format(lat_med)
                + " "
                + "{:.5f}".format(lon_med)
                + " "
                + str(texture_approx_size)
                + " 4096\n"
            )
            f.write("BORDER_TEX ../textures/" + fade_mask_name + "\n")
        elif tri_type in (1, 2) and (not is_overlay):  # XP12 water
            #pass
            f.write("WATER_COLOR_MASK\n")
        elif (tri_type == 1 and not mask_border) or (
            (tri_type == 2) and (is_overlay == "ratio_water")
        ):  # constant transparency level
            f.write("BORDER_TEX ../textures/water_transition.png\n")
            if not os.path.exists(
                os.path.join(tile.build_dir, "textures", "water_transition.png")
            ):
                shutil.copy(
                    os.path.join(FNAMES.Utils_dir, "water_transition.png"),
                    os.path.join(tile.build_dir, "textures"),
                )
        elif (tri_type in (1, 2)) and (not tile.imprint_masks_to_dds):
            # border_tex mask (sea overlay, or feathered inland shore)
            f.write(
                "LOAD_CENTER_BORDER "
                + "{:.5f}".format(lat_med)
                + " "
                + "{:.5f}".format(lon_med)
                + " "
                + str(texture_approx_size)
                + " "
                + str(4096 // 2 ** (zoomlevel - tile.mask_zl))
                + "\n"
            )
            f.write(
                "BORDER_TEX ../textures/"
                + FNAMES.mask_file(
                    til_x_left, til_y_top, zoomlevel, provider_code
                )
                + "\n"
            )

        # Hack/TODO
        # Should we use decals on ocean floor ? 
        #if (not tri_type) and (tile.use_decal_on_terrain):
        if (tri_type != 1) and (tile.use_decal_on_terrain):
            f.write("DECAL_LIB lib/g10/decals/maquify_2_green_key.dcl\n")

        if tri_type in (1, 2):
            f.write("WET\n")
        else:
            f.write("NO_ALPHA\n")

        if (
            (tri_type in (1, 2))
            or (fade_mask_name is not None)
            or (not tile.terrain_casts_shadows)
        ):
            f.write("NO_SHADOW\n")

        return ter_file_name


################################################################################

################################################################################
def remap_water_tri_type(raw_tri_type, use_masks_for_inland, has_water=7):
    """Collapse mesh water bits to the DSF classes 0=land, 1=inland, 2=sea.

    Mapped inland water WINS over coastline sea: a triangle carrying
    both the WATER and SEA bits (an OSM water polygon the sea flood also
    reached — the Ria Formosa behind rings cut at tile edges) is INLAND,
    matching :func:`O4_Mask_Utils.water_type_is_inland`.  SEA_EQUIV
    keeps the sea class, and ``use_masks_for_inland`` still promotes
    inland water to the sea class as before.
    """
    water_bits = raw_tri_type & has_water
    if not water_bits:
        return 0
    inland = bool(water_bits & 1) and not (water_bits & 4)
    if inland and not use_masks_for_inland:
        return 1
    return 2


################################################################################
def _remap_water_tri_types(raw_tri_types, use_masks_for_inland, has_water=7):
    """:func:`remap_water_tri_type` of every element of the array
    ``raw_tri_types``, by one call per DISTINCT attribute value."""
    (values, where) = numpy.unique(raw_tri_types, return_inverse=True)
    classes = numpy.array(
        [remap_water_tri_type(int(value), use_masks_for_inland, has_water)
         for value in values.tolist()],
        dtype=raw_tri_types.dtype)
    return classes[where.reshape(-1)]


def _triangle_rows(node_coords, tri_idx, tri_types, nbr_tris, zoomlevel,
                   chunk=1 << 16):
    """``(n1, n2, n3, tri_type, square)`` of each of the first
    ``nbr_tris`` triangles, in order, as Python ints; ``square`` is the
    ``GEO.wgs84_to_orthogrid`` key of the triangle's barycentre at
    ``zoomlevel`` (the texture square the loops look up).

    The DSF triangle loops read one element at a time; a numpy element
    read and the arithmetic on the numpy scalar it returns cost several
    times a list's, and the square one call per triangle (#850).  The
    values are the same (``O4_Geo_Arrays``), and a chunk bounds the lists
    held at once."""
    for start in range(0, nbr_tris, chunk):
        stop = min(start + chunk, nbr_tris)
        corners = tri_idx[3 * start:3 * stop].reshape(-1, 3)
        (til_x, til_y) = _triangle_squares(node_coords, corners, zoomlevel)
        yield from zip(corners[:, 0].tolist(), corners[:, 1].tolist(),
                       corners[:, 2].tolist(), tri_types[start:stop].tolist(),
                       zip(til_x.tolist(), til_y.tolist(), strict=True),
                       strict=True)


def _triangle_squares(node_coords, corners, zoomlevel, chunk=1 << 16):
    """``(til_x, til_y)``: the ``GEO.wgs84_to_orthogrid`` square of each
    ``corners`` row's barycentre at ``zoomlevel``, int64 arrays."""
    lons = node_coords[0::5]
    lats = node_coords[1::5]
    squares = []
    for start in range(0, len(corners), chunk):
        rows = corners[start:start + chunk]
        lon = lons[rows]
        lat = lats[rows]
        squares.append(GEO_ARRAYS.wgs84_to_orthogrid(
            (lat[:, 0] + lat[:, 1] + lat[:, 2]) / 3,
            (lon[:, 0] + lon[:, 1] + lon[:, 2]) / 3, zoomlevel))
    if not squares:
        return (numpy.zeros(0, dtype=numpy.int64),) * 2
    return tuple(numpy.concatenate(part) for part in zip(*squares, strict=True))


def _land_terrain_indices(terrain_map, node_coords, tri_idx, tri_types,
                          nbr_tris, chunk=1 << 16):
    """The default-landclass terrain index under each land triangle's
    centroid (``tri_types`` 0), ``-1`` for the others: per row, what
    ``terrain_map.terrain_index_at`` answers for the centroid the DSF loop
    computes (the same sum of the same floats), one tree query per chunk
    instead of one per triangle (#1264)."""
    indices = numpy.full(nbr_tris, -1, dtype=numpy.int64)
    lons = node_coords[0::5]
    lats = node_coords[1::5]
    land = numpy.flatnonzero(numpy.asarray(tri_types[:nbr_tris]) == 0)
    for start in range(0, len(land), chunk):
        rows = land[start:start + chunk]
        corners = tri_idx[:3 * nbr_tris].reshape(-1, 3)[rows]
        lon = lons[corners]
        lat = lats[corners]
        indices[rows] = terrain_map.terrain_indices_at(
            (lon[:, 0] + lon[:, 1] + lon[:, 2]) / 3,
            (lat[:, 0] + lat[:, 1] + lat[:, 2]) / 3)
    return indices


def _covered_triangles(airport_geometry, node_coords, tri_idx, nbr_tris):
    """``airport_geometry.covers`` of each triangle's centroid (the same
    sum of the same floats the DSF loops compute), one bulk query
    (:meth:`O4_Airport_Fade_Masks.AirportOrthoGeometry.covers_many`,
    #1264), as a list of bools."""
    corners = tri_idx[:3 * nbr_tris].reshape(-1, 3)
    lon = node_coords[0::5][corners]
    lat = node_coords[1::5][corners]
    return airport_geometry.covers_many(
        (lon[:, 0] + lon[:, 1] + lon[:, 2]) / 3,
        (lat[:, 0] + lat[:, 1] + lat[:, 2]) / 3).tolist()


def extract_elevation_and_bathymetry_data(lat, lon):
    UI.vprint(1, "     Extracting some rasters from X-Plane's Global Scenery")
    global_scenery_dsf = os.path.join(
        OVL.custom_overlay_src,
        "Earth nav data",
        FNAMES.long_latlon(lat, lon) + ".dsf",
    )
    if not os.path.exists(global_scenery_dsf):
        global_scenery_dsf = os.path.join(
        OVL.custom_overlay_src_alternate,
        "Earth nav data",
        FNAMES.long_latlon(lat, lon) + ".dsf",
        )
    if not os.path.exists(global_scenery_dsf):
        UI.exit_message_and_bottom_line(
            "   ERROR: file ",
            global_scenery_dsf,
            "absent. Global Scenery directory needs to be set in the config ",
            "window first.",
            code="overlay_source_missing",
        )
        return (b"", b"")
    tmp_file = os.path.join(
        FNAMES.Tmp_dir, FNAMES.short_latlon(lat, lon) + ".dsf"
    )
    UI.vprint(2, "     Making a copy of the Global Scenery DSF in tmp dir")
    try:
        os.makedirs(FNAMES.Tmp_dir, exist_ok=True)
        shutil.copy(global_scenery_dsf, tmp_file)
    except:
        UI.exit_message_and_bottom_line(
            "     ERROR: could not copy it. Disk full, write permissions,",
            " erased tmp dir ?",
            code="output_folder_unwritable",
        )
        return (b"", b"")

    f = open(tmp_file, "rb")
    dsfid = f.read(2).decode("ascii")
    f.close()
    if dsfid == "7z":
        UI.vprint(2, "     The original DSF is a 7z archive, uncompressing...")
        os.replace(tmp_file, tmp_file + ".7z")
        command = [OVL.unzip_cmd, "e", f"-o{FNAMES.Tmp_dir}", f"{tmp_file}.7z"]
        subprocess.run(command, **UI.external_tool_keyword_arguments(command))
        os.remove(tmp_file + '.7z')
    file_len = os.path.getsize(tmp_file)
    f = open(tmp_file, "rb")
    # read filetype cookie
    dsfid = f.read(8).decode("ascii")
    if dsfid != "XPLNEDSF":
        UI.exit_message_and_bottom_line("     ERROR: Corrupted DSF file.",
                                        code="overlay_source_missing")
        os.remove(tmp_file)
        return (b"", b"")
    # skip format number
    f.read(4)
    # read atoms
    atoms_len = file_len - 12 - 16  # 12 for HDR and 16 for MD5
    atoms_consumed = 0
    while atoms_consumed < atoms_len:
        atom_hdr = f.read(4).decode("ascii")
        atom_len = struct.unpack("<I", f.read(4))[0]
        if atom_hdr == "SMED":
            bDEMS_orig = f.read(atom_len - 8)
            bDEMS = b""
            bELEV = b""
            g = io.BytesIO(bDEMS_orig)
            consumed = 8
            i = 0
            while consumed < atom_len:
                bH = g.read(4)
                sub_atom_hdr = bH.decode("ascii")
                bL = g.read(4)
                sub_atom_len = struct.unpack("<I", bL)[0]
                bDATA = g.read(sub_atom_len - 8)
                if (sub_atom_len > 100):
                    i += 1
                    if (i == 1):
                        bELEV = bDATA
                    elif (i == 2):
                        # XP bathy data for inland water is only partial,
                        # we use a safe margin = DEM_elev - 2 to cope with it
                        bathy = numpy.frombuffer(bDATA, dtype=numpy.int16)
                        safe  = numpy.frombuffer(bELEV, dtype=numpy.int16) - 2 
                        bathy = numpy.minimum(bathy, safe)
                        bDATA = bytes(bathy)
                bDEMS += bH + bL + bDATA
                consumed += sub_atom_len
            g.close()
        elif atom_hdr == "NFED":
            consumed = 8
            while consumed < atom_len:
                sub_atom_hdr = f.read(4).decode("ascii")
                sub_atom_len = struct.unpack("<I", f.read(4))[0]
                data = f.read(sub_atom_len - 8)
                if sub_atom_hdr == "NMED":
                    bDEMN = data
                consumed += sub_atom_len
        else:
            f.read(atom_len - 8)

        atoms_consumed += atom_len

    f.close()
    os.remove(tmp_file)

    return (bDEMN, bDEMS)


################################################################################
# Measured coastal bathymetry for the DSF rasters
# (docs/specs/coastal-bathymetry-spec.md section 5).
################################################################################
DSF_RASTER_POSTS = 1201
# IMED layout verified against the X-Plane 12 Global Scenery donor:
# version=1, bytes-per-post=2 (int16), flags=5, square post grid,
# scale=1.0, offset=0.0.
_DSF_RASTER_HEADER = struct.pack(
    "<BBHIIff", 1, 2, 5, DSF_RASTER_POSTS, DSF_RASTER_POSTS, 1.0, 0.0
)


def _raster_sub_atoms(raster_int16) -> bytes:
    """One raster as its IMED + DMED sub-atom byte string."""
    data = raster_int16.tobytes()
    return (
        b"IMED"
        + struct.pack("<I", 8 + len(_DSF_RASTER_HEADER))
        + _DSF_RASTER_HEADER
        + b"DMED"
        + struct.pack("<I", 8 + len(data))
        + data
    )


def tile_elevation_post_grid(tile):
    """The tile's smoothed base DEM on the DSF post grid (row 0 = south).

    Reuses ``tile.dem`` when a step already loaded it; otherwise loads the
    same source the masks step would (``custom_dem`` head, else the
    default base).  Returns an int16 ``1201 x 1201`` array or ``None``.
    A tile laid down from a tile bundle reads the bundle's grid instead
    (``O4_DSF_Data_Inputs``, #1699): it has no DEM.
    """
    import O4_DSF_Data_Inputs as DSFDATA
    carried = DSFDATA.bundled(tile)
    if carried is not None:
        return carried["elevation"]
    dem = getattr(tile, "dem", None)
    if dem is None:
        try:
            fill_nodata = tile.fill_nodata or "to zero"
            source = (
                (";" in tile.custom_dem) and tile.custom_dem.split(";")[0]
            ) or tile.custom_dem
            dem = DEM.DEM(
                tile.lat,
                tile.lon,
                source,
                fill_nodata,
                info_only=False,
                elevation_level=getattr(tile, "elevation_level", "auto"),
            )
        except Exception as error:
            UI.vprint(
                1,
                "   WARNING: no elevation source for the synthesized DSF"
                " raster:",
                str(error),
            )
            return None
    posts = DSF_RASTER_POSTS
    # The DEM works in TILE-RELATIVE degree offsets (x, y in 0..1), not
    # absolute coordinates — its extent is roughly -0.01..1.01.
    post_positions = numpy.arange(posts) / (posts - 1)
    relative_longitudes = numpy.tile(post_positions, posts)
    relative_latitudes = numpy.repeat(post_positions, posts)
    sample_points = numpy.column_stack(
        (relative_longitudes, relative_latitudes)
    )
    elevations = numpy.asarray(dem.alt_vec(sample_points)).reshape(
        posts, posts
    )  # row 0 = south: relative latitudes repeat ascending
    return numpy.clip(numpy.round(elevations), -32768, 32767).astype(
        numpy.int16
    )


def _measured_band(tile):
    """``(has a band, the band on the DSF post grid | None)``: the
    measured coastal bathymetry the DSF rasters splice in — a tile
    bundle's when the tile was laid down from one (``O4_DSF_Data_Inputs``,
    #1699: the band reads the tile's OSM coastline and elevation cells),
    else the band's own."""
    import O4_Bathymetry_Band as BATHYBAND
    import O4_DSF_Data_Inputs as DSFDATA
    carried = DSFDATA.bundled(tile)
    if carried is not None:
        return carried["band"], carried["measured"]
    band_vrt = BATHYBAND.ensure_bathymetry_band(tile)
    if band_vrt is None:
        return False, None
    return True, BATHYBAND.warp_band_to_post_grid(
        band_vrt, tile.lat, tile.lon, DSF_RASTER_POSTS)


def synthesize_elevation_and_bathymetry_data(tile):
    """Build the DSF ``elevation`` + ``sea_level`` rasters from scratch.

    Used when no Global Scenery donor DSF is installed for the tile (the
    Hawaii case): the elevation raster comes from the tile's base DEM and
    the sea_level raster from the measured coastal bathymetry band, with
    the donor's own ``elevation - 2`` convention wherever the band has no
    data.  Returns ``(b"", b"")`` (the legacy no-donor result) when the
    band or the DEM is unavailable.
    """
    (has_band, measured) = _measured_band(tile)
    if not has_band:
        return (b"", b"")
    elevation = tile_elevation_post_grid(tile)
    if elevation is None:
        return (b"", b"")
    UI.vprint(
        1,
        "     Synthesizing the DSF elevation and sea_level rasters from"
        " measured bathymetry.",
    )
    sea_level = (elevation - 2).astype(numpy.int16)
    if measured is not None:
        valid_water = (measured > -32000.0) & (measured <= 0.0)
        sea_level[valid_water] = numpy.clip(
            numpy.round(
                numpy.minimum(
                    measured[valid_water],
                    (elevation[valid_water] - 2).astype(numpy.float32),
                )
            ),
            -32768,
            32767,
        ).astype(numpy.int16)
    bDEMN = b"elevation\0sea_level\0"
    bDEMS = _raster_sub_atoms(elevation) + _raster_sub_atoms(sea_level)
    return (bDEMN, bDEMS)


def splice_measured_bathymetry(tile, bDEMN, bDEMS):
    """Replace the sea part of the donor's sea_level raster with measured
    depths (``dsf_bathymetry=True``).  The donor blob's other rasters are
    preserved byte-identically; on any mismatch (no band, unexpected
    raster shape) the donor bytes are returned untouched.
    """
    (has_band, measured) = _measured_band(tile)
    if not has_band or not bDEMS or measured is None:
        return (bDEMN, bDEMS)

    def measured_over_the_sea(elevation, sea_level):
        valid_water = (measured > -32000.0) & (measured <= 0.0)
        sea_level[valid_water] = numpy.clip(
            numpy.round(
                numpy.minimum(
                    measured[valid_water],
                    (elevation[valid_water] - 2).astype(numpy.float32),
                )
            ),
            -32768,
            32767,
        ).astype(numpy.int16)
        UI.vprint(
            1,
            "     Splicing measured bathymetry into the donor"
            " sea_level raster.",
        )
        return sea_level

    return (bDEMN, edit_sea_level(bDEMS, measured_over_the_sea))


def edit_sea_level(bDEMS, edit):
    """``bDEMS`` with its ``sea_level`` raster replaced by
    ``edit(elevation, sea_level)`` (both ``1201 x 1201`` int16, row 0
    south; ``sea_level`` a writable copy).  The other sub-atoms are kept
    byte for byte; a blob whose rasters are not that shape is returned
    unedited.
    """
    # Walk the sub-atom concatenation exactly like the extraction loop:
    # the first two large DMED payloads are elevation then sea_level.
    expected_bytes = 2 * DSF_RASTER_POSTS * DSF_RASTER_POSTS
    position = 0
    large_payloads_seen = 0
    elevation = None
    rebuilt = b""
    while position < len(bDEMS):
        sub_atom_header = bDEMS[position : position + 4]
        (sub_atom_length,) = struct.unpack(
            "<I", bDEMS[position + 4 : position + 8]
        )
        payload = bDEMS[position + 8 : position + sub_atom_length]
        if sub_atom_header == b"DMED" and len(payload) > 100:
            large_payloads_seen += 1
            if large_payloads_seen == 1 and len(payload) == expected_bytes:
                elevation = numpy.frombuffer(
                    payload, dtype=numpy.int16
                ).reshape(DSF_RASTER_POSTS, DSF_RASTER_POSTS)
            elif (
                large_payloads_seen == 2
                and len(payload) == expected_bytes
                and elevation is not None
            ):
                sea_level = (
                    numpy.frombuffer(payload, dtype=numpy.int16)
                    .reshape(DSF_RASTER_POSTS, DSF_RASTER_POSTS)
                    .copy()
                )
                payload = edit(elevation, sea_level).tobytes()
        rebuilt += (
            sub_atom_header
            + struct.pack("<I", 8 + len(payload))
            + payload
        )
        position += sub_atom_length
    return rebuilt


def inland_bed(bDEMS, node_coords, tri_idx, tri_types, tile):
    """Inland water's own shallow bed (#1395, RULINGS 2026-10-26f):
    ``(bDEMS, node_scale)`` with the ``sea_level`` raster set to the
    surface less ``BATHY.INLAND_BED_DEPTH_M`` under inland water, and the
    per-vertex ratio factor that caps what the raster cannot follow
    (``node_scale`` is ``None`` when the blob has no such raster).
    """
    result = {}

    def own_bed(_elevation, sea_level):
        posts = BATHY.set_inland_bed(
            sea_level, node_coords, tri_idx, tri_types, tile.lat, tile.lon)
        result["scale"] = BATHY.inland_depth_scale(
            sea_level, node_coords, tri_idx, tri_types, tile.lat, tile.lon)
        UI.vprint(
            1,
            "     Inland water bed: " + str(posts) + " sea_level posts set "
            + str(BATHY.INLAND_BED_DEPTH_M) + " m under the surface.",
        )
        return sea_level

    bDEMS = edit_sea_level(bDEMS, own_bed)
    return (bDEMS, result.get("scale"))


def _global_scenery_donor_exists(lat, lon) -> bool:
    """Is a Global Scenery DSF installed for this tile (either source)?"""
    for overlay_source in (
        OVL.custom_overlay_src,
        OVL.custom_overlay_src_alternate,
    ):
        if not overlay_source:
            continue
        if os.path.exists(
            os.path.join(
                overlay_source,
                "Earth nav data",
                FNAMES.long_latlon(lat, lon) + ".dsf",
            )
        ):
            return True
    return False


def elevation_and_bathymetry_data(tile):
    """Dispatch on ``dsf_bathymetry`` (spec section 5).

    ``False``: donor copy exactly as before.  ``auto``: donor copy when
    installed, synthesis from the bathymetry band when not.  ``True``:
    donor copy with measured depths spliced over the sea, full synthesis
    when no donor is installed.
    """
    setting = str(getattr(tile, "dsf_bathymetry", "auto"))
    if setting == "False":
        return extract_elevation_and_bathymetry_data(tile.lat, tile.lon)
    if _global_scenery_donor_exists(tile.lat, tile.lon):
        (bDEMN, bDEMS) = extract_elevation_and_bathymetry_data(
            tile.lat, tile.lon
        )
        if setting == "True":
            return splice_measured_bathymetry(tile, bDEMN, bDEMS)
        return (bDEMN, bDEMS)
    return synthesize_elevation_and_bathymetry_data(tile)


################################################################################

################################################################################
def build_dsf(tile, download_queue):
    """Step 4's DSF: the terrain, pools and patches of ``tile``'s mesh.

    The mask squares the texture loops crop are decoded once for the step
    (``O4_Mask_Utils.mask_square_memo``, issue #850), and the default
    DSF's landclass map is parsed once (``O4_Default_Terrain_Map.map_memo``,
    #1264); the body is :func:`_build_dsf_body`."""
    with MASK.mask_square_memo(), DEFTER.map_memo():
        return _build_dsf_body(tile, download_queue)


def _build_dsf_body(tile, download_queue):

    # Texture mode dispatch (see docs/specs/texture-mode-spec.md).  Every
    # branch below that reads this variable is a pure addition guarded by the
    # mode check; the "full_ortho" path is left structurally untouched so its
    # emitted bytes are identical to before this feature.
    texture_mode = getattr(tile, "texture_mode", "full_ortho")
    default_terrain_map = None
    airport_geometry = None
    # decision 9 (non-projected fallback) bookkeeping.
    default_terrain_paths = []
    projected_terrain_counter = Counter()
    default_terrain_substitutions = 0
    # THE MESH OWNS THE WATER: land triangles whose landclass terrain is a
    # water terrain, and the ones held back until a land majority exists.
    default_terrain_water_substitutions = 0
    deferred_water_painted = []
    # Both default_xplane and airport_ortho lay a default-landclass physical
    # base under every land triangle (decision 4); airport_ortho draws ortho
    # overlays above it only where covers(...) holds.
    if texture_mode in ("default_xplane", "airport_ortho"):
        default_terrain_map = DEFTER.DefaultTerrainMap.from_tile(
            tile.lat, tile.lon
        )
        if default_terrain_map is None:
            # Fail loudly rather than silently falling back to orthophotos.
            raise RuntimeError(
                "texture_mode='"
                + texture_mode
                + "' requires the default Global "
                "Scenery base-mesh DSF for tile "
                + FNAMES.short_latlon(tile.lat, tile.lon)
                + ", but none could be read under "
                "O4_Overlay_Utils.custom_overlay_src ("
                + repr(OVL.custom_overlay_src)
                + ") or custom_overlay_src_alternate ("
                + repr(OVL.custom_overlay_src_alternate)
                + "). Set the X-Plane / Global Scenery directory in the "
                "config window first."
            )
        default_terrain_paths = default_terrain_map.terrain_paths
    if texture_mode == "airport_ortho":
        airport_geometry = FADE.build_airport_ortho_geometry(tile)

    # The texture of each mesh block asks the provider, square by square,
    # what it has inside the airport boundaries (#2107): network answers,
    # waited for beside the mesh read and the water recut, holding no core
    # (#1264).  Nothing before the point pools reads it.
    customzl = OVERLAP.beside(zone_list_to_ortho_dico, tile,
                              what="DSF texture zones", needs_core=False)

    # The DEM and bathymetry rasters read the tile alone (GDAL and DSFTool,
    # the GIL released): fetched beside the mesh read and the water recut
    # on a free machine slot (#1264), inline when none is free.
    rasters = OVERLAP.beside(elevation_and_bathymetry_data, tile,
                             what="DSF rasters")

    # 1 Read mesh file
    UI.vprint(1, "-> Reading mesh file")
    mesh_filename = FNAMES.mesh_file(tile.build_dir, tile.lat, tile.lon)
    (mesh_version, nbr_nodes, node_coords, nbr_tris, tri_idx, tri_types) \
            = MESH.read_mesh_file(mesh_filename)

    # A thin steep face needs finer pools than the node count gives (#2356);
    # read here, while the triangles still say which are a patch's (the
    # water recut keeps the mesh's node numbers).
    wall_nodes = WALLS.wall_nodes(node_coords, tri_idx, tri_types, nbr_tris,
                                  tile.lat, quad_init_level)

    # 2 Remap tri_types in (0,1,2)
    has_water = 7 if (mesh_version >= 1.3) else 3
    patch_tris = CLIFF.patch_tris(tri_types)
    tri_types[:nbr_tris] = _remap_water_tri_types(
        tri_types[:nbr_tris], tile.use_masks_for_inland, has_water)

    # 3 Recut water tris for XP12
    UI.vprint(1, "-> Adapting water triangles to XP12 requirements")
    (nbr_nodes, node_coords, node_types, node_is_coast, nbr_tris, tri_idx, 
        tri_types) = BATHY.recut_water_tris(node_coords, tri_idx, tri_types)

    # 4 Compute bathymetry depth ratio bounds based on masks
    UI.vprint(1, "-> Computing bathymetry depth ratio bounds based on distance masks")
    node_bathy = BATHY.compute_depth_ratio_bounds_from_masks(
                            nbr_nodes, node_coords, node_types, tile)
    # Inland water has no distance mask: ramp its depth from its own
    # shoreline the same way, or a pond is drawn as a pit (#1336).
    BATHY.inland_depth_from_shore(
        node_bathy, node_coords, tri_idx, tri_types, tile.lat)

    # Transfer DEM and bathymetry raster from Global Scenery tiles, or
    # synthesize / splice them from measured coastal bathymetry
    # (docs/specs/coastal-bathymetry-spec.md section 5); then inland water
    # gets its own shallow bed, never the sea's depth (#1395).
    (bDEMN, bDEMS) = (rasters.result() if rasters is not None
                      else elevation_and_bathymetry_data(tile))
    (bDEMS, node_scale) = inland_bed(
        bDEMS, node_coords, tri_idx, tri_types, tile)
    dico_customzl = customzl.result()
    
    UI.vprint(1, "-> Computing point pools and texture requirements")

    # 5 Compute quadtree
    if tile.use_masks_for_inland:
        quad_capacity = quad_capacity_low
    else:
        quad_capacity = quad_capacity_high
    pool_quadtree = QuadTree(quad_init_level, quad_capacity)
    # The quadtree and the triangle loops below read node longitudes and
    # latitudes one at a time: from lists, the same floats, several times
    # faster than numpy element reads (#850).
    lons = node_coords[0::5].tolist()
    lats = node_coords[1::5].tolist()
    for i in range(nbr_nodes):
        pool_quadtree.insert(
                float2qquad(lons[i] - tile.lon),
                float2qquad(lats[i] - tile.lat),
                quad_init_level)
    pool_quadtree.refine(wall_nodes.tolist(), WALLS.WALL_POOL_LEVEL)
    pool_quadtree.clean()
    pool_quadtree.statistics()
    
    # 6 Compute pool params
    pool_nbr = len(pool_quadtree)
    idx_node_to_idx_pool = {}
    idx_pool = 0
    key_to_idx_pool = {}
    for key in pool_quadtree:
        key_to_idx_pool[key] = idx_pool
        for idx_node in pool_quadtree[key]["idx_nodes"]:
            idx_node_to_idx_pool[idx_node] = idx_pool
        idx_pool += 1
    pool_param = {}
    node_icoords = numpy.zeros(5 * nbr_nodes, dtype = numpy.uint16)
    for key in pool_quadtree:
        level = len(key[0])
        plist = sorted(list(pool_quadtree[key]["idx_nodes"]))
        node_icoords[[5 * idx_node for idx_node in plist]] = [
            pool_icoord(pool_quadtree.nodes[idx_node][0], level)
            for idx_node in plist
        ]
        node_icoords[[5 * idx_node + 1 for idx_node in plist]] = [
            pool_icoord(pool_quadtree.nodes[idx_node][1], level)
            for idx_node in plist
        ]
        altitudes = node_coords[5 * numpy.array(plist) + 2]
        altmin = floor(altitudes.min())
        altmax = ceil(altitudes.max())
        if altmax - altmin < 770:
            scale_z = 771  # 65535=771*85
            inv_stp = 85
        elif altmax - altmin < 1284:
            scale_z = 1285  # 65535=1285*51
            inv_stp = 51
        elif altmax - altmin < 4368:
            scale_z = 4369  # 65535=4369*15
            inv_stp = 15
        else:
            scale_z = 13107  # 65535=13107*5
            inv_stp = 5
        scal_x = scal_y = 2 ** (-level)
        node_icoords[[5 * idx_node + 2 for idx_node in plist]] = numpy.round(
            (altitudes - altmin) * inv_stp
        )
        pool_param[key_to_idx_pool[key]] = (
            scal_x,
            tile.lon + int(key[0], 2) * scal_x,
            scal_y,
            tile.lat + int(key[1], 2) * scal_y,
            scale_z,
            altmin,
            2,
            -1,
            2,
            -1,
            1,
            0,
            1,
            0,
            1,
            0,
            1,
            0,
        )
    node_icoords[3::5] = numpy.round(
        (1 + tile.normal_map_strength * node_coords[3::5]) / 2 * 65535
    )
    node_icoords[4::5] = numpy.round(
        (1 - tile.normal_map_strength * node_coords[4::5]) / 2 * 65535
    )
    node_icoords = array.array("H", node_icoords)

    
    
    ##########################
    dico_terrains = {}
    overlay_terrains = set()
    # Inland-water terrains whose .ter references the tile mask (the
    # inland shore feather) instead of the constant water_transition:
    # their vertices carry the 9-plane sea-overlay layout below.
    masked_inland_terrains = set()
    treated_textures = set()
    # Cold/warm telemetry for the tile time model: how many of the
    # distinct textures this DSF references were actually queued for
    # download (missing on disk).  One-element list so the nested emit
    # functions can increment it; stashed on the tile after the tri
    # loops.  Purely advisory.
    textures_queued_count = [0]
    skipped_terrains_for_masking = set()
    # We need more pools for textured nodes than for nodes.  Each of the
    # pool_nbr geometric pools is mirrored once per texturing "band"; a node
    # in geometric pool ``idx_pool`` lands in band ``b`` at dsf-pool index
    # ``idx_pool + b * pool_nbr``.  The bands partition the dsf-pool index
    # space as follows:
    #   band 0  [0,          pool_nbr)   plane 7  land with ortho
    #                                             (lon,lat,elev,nx,ny,s,t)
    #   band 1  [pool_nbr, 2*pool_nbr)   plane 9  masked ortho / inland-water
    #                                             overlay (UV1 + UV2)
    #   band 2  [2*pool_nbr,3*pool_nbr)  plane 7  plain XP water
    #                                             (lon,lat,elev,32768,32768,
    #                                              fetch,bathy)
    #   band 3  [3*pool_nbr,4*pool_nbr)  plane 5  default-terrain physical
    #                                             (lon,lat,elev,nx,ny) -- only
    #                                             allocated in default_xplane
    #                                             mode, where it carries the
    #                                             X-Plane default landclass
    #                                             terrain (decision 9: no
    #                                             texture coordinates, valid
    #                                             for PROJECTED terrains).
    default_terrain_band = texture_mode in ("default_xplane", "airport_ortho")
    dsf_pool_nbr = (4 if default_terrain_band else 3) * pool_nbr
    if (tile.water_tech == "XP11 + bathy"):
        # Land with ortho
        dsf_pool_plane = 7 * numpy.ones(dsf_pool_nbr, "int")
        # Masked ortho (UV1 = ortho, UV2 = border_tex (if aplicable))
        dsf_pool_plane[pool_nbr : 2 * pool_nbr] = 9
        # Regular XP water
        dsf_pool_plane[2 * pool_nbr : 3 * pool_nbr] = 7
    elif (tile.water_tech == "XP12"):
        # Land with ortho
        dsf_pool_plane = 7 * numpy.ones(dsf_pool_nbr, "int")
        # Masked ortho : UV1 = fetch/depth UV2 = ortho)
        #           or : UV1 = ortho, V2 = border_tex
        #                for inland water with constant alpha
        dsf_pool_plane[pool_nbr : 2 * pool_nbr] = 9
        # Regular XP water
        dsf_pool_plane[2 * pool_nbr : 3 * pool_nbr] = 7
    else:
        dsf_pool_plane = 7 * numpy.ones(dsf_pool_nbr, "int")
    if default_terrain_band:
        # 5-plane physical default-terrain band (see banding note above).
        dsf_pool_plane[3 * pool_nbr : 4 * pool_nbr] = 5
    # Cliff faces (#2096, option ``cliff_textures``, default ``xpface``,
    # full_ortho only): one more band after the others (9 planes ``synth``
    # / ``xpface``, 7 ``xplane``); none where the arm cannot run.
    cliff_arm = CLIFF.tile_arm(tile, texture_mode)
    cliff_on = cliff_arm is not None
    tile.cliff_plan = None
    if cliff_on:
        dsf_pool_plane, cliff_band = CLIFF.add_cliff_band(
            dsf_pool_plane, pool_nbr, cliff_arm)
        dsf_pool_nbr = len(dsf_pool_plane)
    # Every new point takes its slot through ``point_pools.slot``, which rolls
    # a full band pool (65,536 points: a 16-bit index) over to an overflow
    # pool with the same planes and scale (#2092).  The three names below
    # are views of its growing lists.
    point_pools = POOLS.DsfPointPools(pool_nbr, dsf_pool_plane)
    dsf_pools = point_pools.points
    dsf_pool_length = point_pools.length
    dsf_pool_plane = point_pools.plane
    textured_nodes = {}
    len_textured_nodes = 0
    textured_tris = {}
    total_cross_pool = 0
    ##########################

    bPROP = b""
    bTERT = b""
    bOBJT = b""
    bPOLY = b""
    bNETW = b""
    # bDEMN / bDEMS (the rasters) were read before the depth ratios, for
    # the inland bed (#1395).
    bGEOD = b""
    bCMDS = b""

    nbr_dsfpools_yet_in = 0
    dico_terrains = {"terrain_Water": 0}
    bTERT = bytes("terrain_Water\0", "ascii")
    textured_tris[0] = defaultdict(lambda: array.array("H"))

    # Fade masks are rasterised once per texture tile (airport_ortho mode).
    fade_masks_written = set()

    def _tri_centroid(n1, n2, n3):
        """Absolute (lon, lat) centroid of a triangle, for mode routing."""
        bary_lon = (
            node_coords[5 * n1 + 0]
            + node_coords[5 * n2 + 0]
            + node_coords[5 * n3 + 0]
        ) / 3
        bary_lat = (
            node_coords[5 * n1 + 1]
            + node_coords[5 * n2 + 1]
            + node_coords[5 * n3 + 1]
        ) / 3
        return (bary_lon, bary_lat)

    def emit_physical_default_land(n1, n2, n3, force_path=None,
                                   src_index=None):
        """Physical default-landclass patch for one land triangle (decisions
        3, 4, 9).  Shared by default_xplane and airport_ortho; emits into the
        5-plane band-3 pool with the library terrain path referenced by name
        in ``bTERT`` (no ``.ter`` generated, no ortho download queued).

        ``force_path`` skips the landclass lookup and uses that terrain — the
        deferred flush of triangles the water filter below had to hold back.
        ``src_index`` is the landclass under the centroid when the caller
        has it already (:func:`_land_terrain_indices`).
        """
        nonlocal bTERT, len_textured_nodes, total_cross_pool
        nonlocal default_terrain_substitutions
        nonlocal default_terrain_water_substitutions
        if force_path is not None:
            terrain_path = force_path
        else:
            if src_index is None:
                (bary_lon, bary_lat) = _tri_centroid(n1, n2, n3)
                src_index = default_terrain_map.terrain_index_at(
                    bary_lon, bary_lat)
            terrain_path = (
                default_terrain_paths[src_index]
                if 0 <= src_index < len(default_terrain_paths)
                else ""
            )
            # THE MESH OWNS THE WATER (owner sim read at OTHH 2026-09-17;
            # RULINGS 2026-09-09o (3) water is a datum per triangle, 09z (3)
            # per vertex, 09aj "the shore has no bank").  This triangle is
            # LAND — every water triangle is emitted by the sea pass or by
            # ``emit_plain_water``, never here.  X-Plane's landclass
            # coastline is far coarser than the mesh's, so the terrain under
            # a bank triangle's centroid is routinely a water terrain; taking
            # it would draw the water shader up the bank, several metres
            # above the sea, on a surface the mesh correctly built as land.
            # It is replaced by the running local-majority land terrain (the
            # same machinery decision 9 uses for a non-projected terrain).
            projected = default_terrain_map.is_projected(src_index)
            if DEFTER.is_water_terrain(terrain_path):
                default_terrain_water_substitutions += 1
                if not projected_terrain_counter:
                    # No land majority yet: hold this triangle back and emit
                    # it after the pass, rather than guess (or paint water).
                    deferred_water_painted.append((n1, n2, n3))
                    return
                terrain_path = projected_terrain_counter.most_common(1)[0][0]
            # Decision 9: projected terrains only.  A non-projected terrain
            # (is_projected False; None counts as projected-assumed) is
            # replaced by the running local-majority projected terrain, and
            # the substitution is counted for the end-of-build summary
            # warning.
            elif projected is False:
                default_terrain_substitutions += 1
                if projected_terrain_counter:
                    terrain_path = projected_terrain_counter.most_common(
                        1)[0][0]
            else:
                projected_terrain_counter[terrain_path] += 1
        if terrain_path in dico_terrains:
            terrain_idx = dico_terrains[terrain_path]
        else:
            terrain_idx = len(dico_terrains)
            textured_tris[terrain_idx] = defaultdict(
                lambda: array.array("H")
            )
            dico_terrains[terrain_path] = terrain_idx
            # Library virtual path emitted verbatim, mirroring the
            # terrain_Water seeding (no "terrain/" prefix, no .ter).
            bTERT += bytes(terrain_path + "\0", "ascii")
        tri_p = array.array("H")
        for n in (n1, n3, n2):  # ordering for orientation !
            idx_pool = idx_node_to_idx_pool[n]
            node_hash = (
                idx_pool,
                *node_icoords[5 * n : 5 * n + 2],
                terrain_idx,
            )
            if node_hash in textured_nodes:
                (idx_dsfpool, pos_in_pool) = textured_nodes[node_hash]
            else:
                # band 3: (lon, lat, elev, nx, ny), no texture coords
                (idx_dsfpool, pos_in_pool) = point_pools.slot(idx_pool + 3 * pool_nbr)
                dsf_pools[idx_dsfpool].extend(node_icoords[5 * n : 5 * n + 5])
                len_textured_nodes += 1
                textured_nodes[node_hash] = (idx_dsfpool, pos_in_pool)
            tri_p.extend((idx_dsfpool, pos_in_pool))
        if (
            tri_p[:2] == tri_p[2:4]
            or tri_p[2:4] == tri_p[4:]
            or tri_p[4:] == tri_p[:2]
        ):
            return
        if tri_p[0] == tri_p[2] == tri_p[4]:
            textured_tris[terrain_idx][tri_p[0]].extend(
                (tri_p[1], tri_p[3], tri_p[5])
            )
        else:
            total_cross_pool += 1
            textured_tris[terrain_idx]["cross-pool"].extend(tri_p)

    def emit_plain_water(n1, n2, n3):
        """Plain terrain_Water patch (band-2 XP water) for one triangle.
        Used for inland water outside ortho coverage in default_xplane /
        airport_ortho (decision 8), mirroring the sea-pass water emission."""
        nonlocal len_textured_nodes, total_cross_pool
        tri_p = array.array("H")
        for n in (n1, n3, n2):  # ordering for orientation !
            node_hash = (n, 0)
            if node_hash in textured_nodes:
                (idx_dsfpool, pos_in_pool) = textured_nodes[node_hash]
            else:
                (idx_dsfpool, pos_in_pool) = point_pools.slot(
                    idx_node_to_idx_pool[n] + 2 * pool_nbr)
                len_textured_nodes += 1
                textured_nodes[node_hash] = [idx_dsfpool, pos_in_pool]
                dsf_pools[idx_dsfpool].extend(node_icoords[5 * n : 5 * n + 3])
                dsf_pools[idx_dsfpool].extend((32768, 32768))
                ratio_bathy = BATHY.set_depth_ratio(
                    n, node_is_coast, node_bathy, tile, node_scale
                )
                ratio_fetch = 1
                dsf_pools[idx_dsfpool].extend(
                    (int(65535 * ratio_fetch), int(65535 * ratio_bathy))
                )
            tri_p.extend((idx_dsfpool, pos_in_pool))
        if tri_p[0] == tri_p[2] == tri_p[4]:
            textured_tris[0][tri_p[0]].extend((tri_p[1], tri_p[3], tri_p[5]))
        else:
            total_cross_pool += 1
            textured_tris[0]["cross-pool"].extend(tri_p)

    def emit_airport_overlay_ortho(n1, n2, n3, bary_lon, bary_lat):
        """Non-physical orthophoto overlay patch for one covered land triangle
        (airport_ortho, decisions 4-6).  Mirrors the masked-sea overlay path:
        9-plane band-1 pool with the second texture-coordinate pair equal to
        the first, an overlay terrain (flag 2) whose ``.ter`` carries the fade
        mask as ``BORDER_TEX``.  Ortho downloads are queued exactly as
        full_ortho, so only airport-area textures download."""
        nonlocal bTERT, len_textured_nodes, total_cross_pool
        texture_attributes = dico_customzl[
            GEO.wgs84_to_orthogrid(bary_lat, bary_lon, tile.mesh_zl)
        ]
        terrain_key = (texture_attributes, "airport_ortho_overlay")
        if terrain_key in dico_terrains:
            terrain_idx = dico_terrains[terrain_key]
        else:
            terrain_idx = len(dico_terrains)
            textured_tris[terrain_idx] = defaultdict(
                lambda: array.array("H")
            )
            dico_terrains[terrain_key] = terrain_idx
            overlay_terrains.add(terrain_idx)
            texture_file_name = FNAMES.dds_file_name_from_attributes(
                *texture_attributes
            )
            # Queue the ortho download if the DDS is not already present.
            if texture_attributes not in treated_textures:
                target_tex = os.path.join(
                    tile.build_dir, "textures", texture_file_name
                )
                if PLACEHOLDER.needs_build(tile, target_tex):
                    download_queue.put(texture_attributes)
                    textures_queued_count[0] += 1
                else:
                    UI.vprint(
                        2,
                        "   Texture file "
                        + texture_file_name
                        + " already present.",
                    )
                treated_textures.add(texture_attributes)
            # Rasterise the fade mask once per texture tile (skip if cached).
            fade_mask_name = FNAMES.airport_fade_mask_name(*texture_attributes)
            fade_mask_path = os.path.join(
                tile.build_dir, "textures", fade_mask_name
            )
            if texture_attributes not in fade_masks_written:
                if not os.path.exists(fade_mask_path):
                    airport_geometry.write_fade_mask(
                        *texture_attributes, fade_mask_path
                    )
                fade_masks_written.add(texture_attributes)
            terrain_file_name = create_terrain_file(
                tile,
                texture_file_name,
                *texture_attributes,
                0,
                True,
                fade_mask_name=fade_mask_name,
            )
            bTERT += bytes("terrain/" + terrain_file_name + "\0", "ascii")
        tri_p = array.array("H")
        for n in (n1, n3, n2):  # beware of ordering for orientation !
            idx_pool = idx_node_to_idx_pool[n]
            node_hash = (
                idx_pool,
                *node_icoords[5 * n : 5 * n + 2],
                terrain_idx,
            )
            if node_hash in textured_nodes:
                (idx_dsfpool, pos_in_pool) = textured_nodes[node_hash]
            else:
                (s, t) = GEO.st_coord(lats[n], lons[n], *texture_attributes)
                # band 1: (lon, lat, elev, nx, ny, s, t, s, t) -- the border
                # (fade) mask shares the ortho tile's texture coordinates.
                (idx_dsfpool, pos_in_pool) = point_pools.slot(idx_pool + pool_nbr)
                dsf_pools[idx_dsfpool].extend(node_icoords[5 * n : 5 * n + 5])
                dsf_pools[idx_dsfpool].extend(
                    (
                        int(round(s * 65535)),
                        int(round(t * 65535)),
                        int(round(s * 65535)),
                        int(round(t * 65535)),
                    )
                )
                len_textured_nodes += 1
                textured_nodes[node_hash] = (idx_dsfpool, pos_in_pool)
            tri_p.extend((idx_dsfpool, pos_in_pool))
        if (
            tri_p[:2] == tri_p[2:4]
            or tri_p[2:4] == tri_p[4:]
            or tri_p[4:] == tri_p[:2]
        ):
            return
        if tri_p[0] == tri_p[2] == tri_p[4]:
            textured_tris[terrain_idx][tri_p[0]].extend(
                (tri_p[1], tri_p[3], tri_p[5])
            )
        else:
            total_cross_pool += 1
            textured_tris[terrain_idx]["cross-pool"].extend(tri_p)

    def land_terrain_of(texture_attributes, tri_type):
        """``(terrain_idx, is_overlay)`` of a land (``tri_type`` 0) or
        inland-water (1) triangle in ``texture_attributes``, the terrain
        made -- its ``.ter``, mask and download -- when it is new."""
        nonlocal bTERT
        # The entries for the terrain and texture main dictionnaries
        terrain_attributes = (texture_attributes, tri_type)
        is_overlay = False

        # Do we need to build new terrain file(s) ?
        if terrain_attributes in dico_terrains:
            terrain_idx = dico_terrains[terrain_attributes]
            is_overlay = terrain_idx in overlay_terrains
        else:
            terrain_idx = len(dico_terrains)
            textured_tris[terrain_idx] = defaultdict(lambda: array.array("H"))
            dico_terrains[terrain_attributes] = terrain_idx
            is_overlay = tri_type == 1
            if is_overlay:
                overlay_terrains.add(terrain_idx)
            # Inland shore feather: when the masks step built a mask for
            # this texture (any square holding an inland shore, #1981),
            # the inland overlay blends through it — soft shorelines,
            # floored at the ratio_water grey by the mask itself.
            # Squares without one keep the constant blend.
            inland_mask_border = False
            if (
                tri_type == 1
                and not tile.imprint_masks_to_dds
            ):
                inland_mask_image = MASK.needs_mask(
                    tile, *texture_attributes)
                if inland_mask_image:
                    inland_mask_image.save(os.path.join(
                        tile.build_dir,
                        "textures",
                        FNAMES.mask_file(*texture_attributes),
                    ))
                    inland_mask_border = True
                    masked_inland_terrains.add(terrain_idx)
            texture_file_name = FNAMES.dds_file_name_from_attributes(
                *texture_attributes
            )
            # do we need to download a new texture ?
            if texture_attributes not in treated_textures:
                target_tex = os.path.join(
                            tile.build_dir, "textures", texture_file_name
                            )
                rebuild = False
                if PLACEHOLDER.needs_build(tile, target_tex):
                    rebuild = True
                if (rebuild):
                    download_queue.put(texture_attributes)
                    textures_queued_count[0] += 1
                else:
                    UI.vprint(
                        2,
                        "   Texture file "
                        + texture_file_name
                        + " already present.",
                    )
                treated_textures.add(texture_attributes)
            terrain_file_name = create_terrain_file(
                tile,
                texture_file_name,
                *texture_attributes,
                tri_type,
                is_overlay,
                mask_border=inland_mask_border,
            )
            bTERT += bytes("terrain/" + terrain_file_name + "\0", "ascii")
        return (terrain_idx, is_overlay)

    def land_pass():
        """The land and inland-water pass of full_ortho on arrays."""
        def terrain_for(square, tri_type):
            texture_attributes = dico_customzl[square]
            (terrain_idx, _) = land_terrain_of(texture_attributes, tri_type)
            kind = (LANDPASS.LAND if not tri_type
                    else LANDPASS.MASKED
                    if terrain_idx in masked_inland_terrains
                    else LANDPASS.CONSTANT)
            return (terrain_idx, texture_attributes, kind)
        corners = numpy.asarray(tri_idx[:3 * nbr_tris]).reshape(-1, 3)
        pool_of_node = numpy.empty(nbr_nodes, dtype=numpy.int64)
        pool_of_node[numpy.fromiter(idx_node_to_idx_pool.keys(),
                                    dtype=numpy.int64)] = numpy.fromiter(
            idx_node_to_idx_pool.values(), dtype=numpy.int64)
        mesh = (corners, tri_types[:nbr_tris],
                numpy.frombuffer(node_icoords, dtype=numpy.uint16
                                 ).reshape(-1, 5),
                pool_of_node, lons, lats)
        state = (point_pools, pool_nbr, textured_tris, textured_nodes,
                 lambda n: BATHY.set_depth_ratio(
                     n, node_is_coast, node_bathy, tile, node_scale),
                 tile.ratio_water)
        return LANDPASS.emit_land_and_inland_water(
            mesh, _triangle_squares(node_coords, corners, tile.mesh_zl),
            terrain_for, state)

    # Next, we build DSF mesh points (these take into accound texture
    # as well), point pools, etc.

    step = nbr_tris // 100 + 1
    
    # Tri counter for progress_bars
    done = 0
    

    covered_tris = (
        _covered_triangles(airport_geometry, node_coords, tri_idx, nbr_tris)
        if texture_mode == "airport_ortho" else None)

    # First potentially masked water tris
    for (row, (n1, n2, n3, tri_type, square)) in enumerate(_triangle_rows(
            node_coords, tri_idx, tri_types, nbr_tris, tile.mesh_zl)):
        if (tri_type != 2):
            continue
        if done % step == 0:
            UI.progress_bar(1, int(done / step * 0.9))
            if done and not done % (10 * step):
                UI.vprint(1, "     " + str(done // step)
                          + "% of the mesh triangles treated.")
            if UI.red_flag:
                UI.vprint(1, "DSF construction interrupted.")
                return 0
        done += 1
        if texture_mode == "default_xplane":
            # Decision 8: skip the sea-mask branch entirely; every sea
            # triangle takes the plain terrain_Water path (terrain_idx 0,
            # which routes into the "X-Plane water" emission block below).
            terrain_idx = 0
            is_overlay = False
        elif texture_mode == "airport_ortho" and not covered_tris[row]:
            # Decision 8: outside airport ortho coverage sea is plain
            # terrain_Water; covered coastal-airport sea falls through to the
            # full_ortho masked-sea path below.
            terrain_idx = 0
            is_overlay = False
        else:
            texture_attributes = dico_customzl[square]
            # The entries for the terrain and texture main dictionnaries
            terrain_attributes = (texture_attributes, tri_type)
            is_overlay = False

            # Do we need to build new terrain file(s) ?
            if terrain_attributes in dico_terrains:
                terrain_idx = dico_terrains[terrain_attributes]
                is_overlay = terrain_idx in overlay_terrains
            else:
                needs_new_terrain = False
                # if not we need to check with masks values
                if terrain_attributes not in skipped_terrains_for_masking:
                    mask_im = MASK.needs_mask(tile, *texture_attributes)
                    if mask_im:
                        UI.vprint(2, "      Use of an alpha mask.")
                        needs_new_terrain = True
                    else:
                        skipped_terrains_for_masking.add(terrain_attributes)
                        # clean up potential old masks in the tile dir
                        try:
                            os.remove(
                                os.path.join(
                                    tile.build_dir,
                                    "textures",
                                    FNAMES.mask_file(*texture_attributes),
                                )
                            )
                        except:
                            pass
                if needs_new_terrain:
                    terrain_idx = len(dico_terrains)
                    textured_tris[terrain_idx] = defaultdict(
                        lambda: array.array("H")
                    )
                    dico_terrains[terrain_attributes] = terrain_idx

                    # Is it an overlay terrain or the new XP 12 phys water type?
                    # XP11 style => overlay
                    is_overlay = (tile.water_tech == "XP11 + bathy")
                    # No alpha channel in DDS => overlay
                    is_overlay |= not tile.imprint_masks_to_dds

                    if is_overlay:
                        overlay_terrains.add(terrain_idx)

                    texture_file_name = FNAMES.dds_file_name_from_attributes(
                        *texture_attributes
                    )
                    # do we need to (re)build a texture ?
                    if texture_attributes not in treated_textures:
                        target_tex = os.path.join(
                                tile.build_dir, "textures", texture_file_name
                                )
                        rebuild = False
                        if PLACEHOLDER.needs_build(tile, target_tex):
                            rebuild = True
                        elif (tile.imprint_masks_to_dds):
                            # Maybe target_tex was a DXT1, we need DXT5
                            if not TIERS.is_dxt5(target_tex):
                                rebuild = True
                            # Maybe masks were updated after target_tex created
                            target_mask = MASK.mask_name_for_texture(tile,
                                              *texture_attributes)
                            if (os.path.isfile(target_mask)):
                                mask_last_modified = os.path.getmtime(target_mask)
                                tex_last_modified = os.path.getmtime(target_tex)
                                if (tex_last_modified < mask_last_modified):
                                    rebuild = True
                        else:
                            # maybe target_tex was a DXT5, it should ne a DXT1
                            if TIERS.is_dxt5(target_tex):
                                rebuild = True

                        if (rebuild or not tile.imprint_masks_to_dds):
                            mask_im.save(os.path.join(
                                tile.build_dir,
                                "textures",
                                FNAMES.mask_file(*texture_attributes),
                            )
                        )

                        if (rebuild):
                                download_queue.put(texture_attributes)
                                textures_queued_count[0] += 1
                        else:
                            UI.vprint(
                                2,
                                "   Texture file "
                                + texture_file_name
                                + " already present.",
                            )
                        treated_textures.add(texture_attributes)
                    terrain_file_name = create_terrain_file(
                        tile,
                        texture_file_name,
                        *texture_attributes,
                        tri_type,
                        is_overlay
                    )
                    bTERT += bytes(
                        "terrain/" + terrain_file_name + "\0", "ascii"
                    )
                else:
                    terrain_idx = 0

        # We put the tri in the right terrain
        # First the ones associated to the dico_customzl
        if terrain_idx:
            tri_p = array.array("H")
            for n in (n1, n3, n2):  # beware of ordering for orientation !
                idx_pool = idx_node_to_idx_pool[n]
                node_hash = (
                    idx_pool,
                    *node_icoords[5 * n : 5 * n + 2],
                    terrain_idx,
                )
                if node_hash in textured_nodes:
                    (idx_dsfpool, pos_in_pool) = textured_nodes[node_hash]
                else:
                    (s, t) = GEO.st_coord(
                        lats[n], lons[n], *texture_attributes
                    )
                    # BEWARE : normal coordinates are pointing (EAST,SOUTH)
                    # in X-Plane, not (EAST,NORTH) ! (cfr DSF specs), so v -> -v
                    if is_overlay: 
                        (idx_dsfpool, pos_in_pool) = point_pools.slot(idx_pool + pool_nbr)
                        # border_tex masks with original normal
                        dsf_pools[idx_dsfpool].extend(
                            node_icoords[5 * n : 5 * n + 5]
                        )
                        dsf_pools[idx_dsfpool].extend(
                            (
                                int(round(s * 65535)),
                                int(round(t * 65535)),
                                int(round(s * 65535)),
                                int(round(t * 65535)),
                            )
                        )
                    else:  # dtx5 dds with mask included
                        (idx_dsfpool, pos_in_pool) = point_pools.slot(idx_pool + pool_nbr)
                        dsf_pools[idx_dsfpool].extend(
                            node_icoords[5 * n : 5 * n + 5]
                        )
                        # TODO (improve fetch values)
                        ratio_bathy = BATHY.set_depth_ratio(n, node_is_coast,
                                                            node_bathy, tile, node_scale)
                        ratio_fetch = 1
                        dsf_pools[idx_dsfpool].extend(
                            (int(65535 * ratio_fetch), int(65535 * ratio_bathy), 
                             int(round(s * 65535)), int(round(t * 65535)))
                        )
                    len_textured_nodes += 1
                    textured_nodes[node_hash] = (idx_dsfpool, pos_in_pool)
                tri_p.extend((idx_dsfpool, pos_in_pool))
            # some triangles could be reduced to nothing by the pool snapping,
            # we skip thme (possible killer to X-Plane's drapping of roads ?)
            if (
                tri_p[:2] == tri_p[2:4]
                or tri_p[2:4] == tri_p[4:]
                or tri_p[4:] == tri_p[:2]
            ):
                continue
            if tri_p[0] == tri_p[2] == tri_p[4]:
                textured_tris[terrain_idx][tri_p[0]].extend(
                    (tri_p[1], tri_p[3], tri_p[5])
                )
            else:
                total_cross_pool += 1
                textured_tris[terrain_idx]["cross-pool"].extend(tri_p)
        # X-Plane water
        if (not terrain_idx) or is_overlay: 
            tri_p = array.array("H")
            for n in (n1, n3, n2):  # beware of ordering for orientation !
                node_hash = (n, 0)
                if node_hash in textured_nodes:
                    (idx_dsfpool, pos_in_pool) = textured_nodes[node_hash]
                else:
                    (idx_dsfpool, pos_in_pool) = point_pools.slot(
                        idx_node_to_idx_pool[n] + 2 * pool_nbr)
                    len_textured_nodes += 1
                    textured_nodes[node_hash] = [idx_dsfpool, pos_in_pool]
                    # in some cases we might prefer to use normal shading for
                    # some sea triangles too (albedo continuity with elevation
                    # derived masks)
                    # dsf_pools[idx_dsfpool].extend(node_icoords[5*n:5*n+5])
                    dsf_pools[idx_dsfpool].extend(
                        node_icoords[5 * n : 5 * n + 3]
                    )
                    dsf_pools[idx_dsfpool].extend((32768, 32768))
                    ratio_bathy = BATHY.set_depth_ratio(n, node_is_coast,
                                                        node_bathy, tile, node_scale)
                    # TODO improve bathy and fetch ratio variety
                    ratio_fetch = 1
                    dsf_pools[idx_dsfpool].extend((int(65535 * ratio_fetch),
                                                   int(65535 * ratio_bathy))) 
                tri_p.extend((idx_dsfpool, pos_in_pool))
            if tri_p[0] == tri_p[2] == tri_p[4]:
                textured_tris[0][tri_p[0]].extend(
                    (tri_p[1], tri_p[3], tri_p[5])
                )
            else:
                total_cross_pool += 1
                textured_tris[0]["cross-pool"].extend(tri_p)

    # Second land and inland water tris with no mask
    land_terrain = (
        _land_terrain_indices(default_terrain_map, node_coords, tri_idx,
                              tri_types, nbr_tris).tolist()
        if default_terrain_map is not None else None)
    # full_ortho: the whole pass on arrays (O4_DSF_Land_Pass, #850); the
    # other texture modes walk it below.
    if texture_mode == "full_ortho":
        (new_points, cross) = land_pass()
        len_textured_nodes += new_points
        total_cross_pool += cross
        UI.progress_bar(1, 90)
        if UI.red_flag:
            UI.vprint(1, "DSF construction interrupted.")
            return 0
    walked = (() if texture_mode == "full_ortho" else _triangle_rows(
        node_coords, tri_idx, tri_types, nbr_tris, tile.mesh_zl))
    for (row, (n1, n2, n3, tri_type, square)) in enumerate(walked):
        if (tri_type == 2):
            continue
        
        if done % step == 0:
            UI.progress_bar(1, int(done / step * 0.9))
            if done and not done % (10 * step):
                UI.vprint(1, "     " + str(done // step)
                          + "% of the mesh triangles treated.")
            if UI.red_flag:
                UI.vprint(1, "DSF construction interrupted.")
                return 0
        done += 1
        if texture_mode == "default_xplane":
            # Land: physical default landclass terrain at the centroid
            # (decisions 3-4); inland water: plain terrain_Water (decision 8).
            if not tri_type:
                emit_physical_default_land(n1, n2, n3,
                                           src_index=land_terrain[row])
            else:
                emit_plain_water(n1, n2, n3)
            continue
        if texture_mode == "airport_ortho":
            (bary_lon, bary_lat) = _tri_centroid(n1, n2, n3)
            covered = covered_tris[row]
            if not tri_type:
                # Physical default-landclass base under every land triangle
                # (decision 4); an ortho overlay is added on top only within
                # the airport boundary + fade band (decisions 5-6).
                emit_physical_default_land(n1, n2, n3,
                                           src_index=land_terrain[row])
                if covered:
                    emit_airport_overlay_ortho(
                        n1, n2, n3, bary_lon, bary_lat
                    )
                continue
            # Inland water: covered coastal-airport water keeps the full_ortho
            # masked behavior (fall through); elsewhere plain terrain_Water.
            if not covered:
                emit_plain_water(n1, n2, n3)
                continue
        texture_attributes = dico_customzl[square]
        (terrain_idx, is_overlay) = land_terrain_of(texture_attributes, tri_type)
        # We put the tri in the right terrain
        # First the ones associated to the dico_customzl
        # Each corner's (dsf pool, position): tuples, compared and
        # emitted as the 16-bit triangle record did (#850).
        corners = []
        for n in (n1, n3, n2):  # beware of ordering for orientation !
            idx_pool = idx_node_to_idx_pool[n]
            node_hash = (
                idx_pool,
                node_icoords[5 * n],
                node_icoords[5 * n + 1],
                terrain_idx,
            )
            if node_hash in textured_nodes:
                (idx_dsfpool, pos_in_pool) = textured_nodes[node_hash]
            else:
                (s, t) = GEO.st_coord(lats[n], lons[n], *texture_attributes)
                # BEWARE : normal coordinates are pointing (EAST,SOUTH) in 
                # X-Plane, not (EAST,NORTH) ! (cfr DSF specs), so v -> -v
                if not tri_type:  # land
                    (idx_dsfpool, pos_in_pool) = point_pools.slot(idx_pool)
                    dsf_pools[idx_dsfpool].extend(
                        node_icoords[5 * n : 5 * n + 5]
                    )
                    dsf_pools[idx_dsfpool].extend(
                        (int(round(s * 65535)), int(round(t * 65535)))
                    )
                elif terrain_idx in masked_inland_terrains:
                    # Feathered inland shore: the mask is the border
                    # texture, sampled at the ortho coordinates — the
                    # same 9-plane layout as the masked sea overlay.
                    (idx_dsfpool, pos_in_pool) = point_pools.slot(idx_pool + pool_nbr)
                    dsf_pools[idx_dsfpool].extend(
                        node_icoords[5 * n : 5 * n + 5]
                    )
                    dsf_pools[idx_dsfpool].extend(
                        (
                            int(round(s * 65535)),
                            int(round(t * 65535)),
                            int(round(s * 65535)),
                            int(round(t * 65535)),
                        )
                    )
                else:  # inland water, constant blend
                    (idx_dsfpool, pos_in_pool) = point_pools.slot(idx_pool + pool_nbr)
                    # constant alpha overlay with flat shading
                    dsf_pools[idx_dsfpool].extend(
                        node_icoords[5 * n : 5 * n + 3]
                    )
                    dsf_pools[idx_dsfpool].extend(
                        (
                            32768,
                            32768,
                            int(round(s * 65535)),
                            int(round(t * 65535)),
                            0,
                            int(round(tile.ratio_water * 65535)),
                        )
                    )
                len_textured_nodes += 1
                textured_nodes[node_hash] = (idx_dsfpool, pos_in_pool)
            corners.append((idx_dsfpool, pos_in_pool))
        (first, second, third) = corners
        # some triangles could be reduced to nothing by the pool snapping,
        # we skip them (possible killer to X-Plane's drapping of roads ?)
        if first == second or second == third or third == first:
            continue
        if first[0] == second[0] == third[0]:
            textured_tris[terrain_idx][first[0]].extend(
                (first[1], second[1], third[1])
            )
        else:
            total_cross_pool += 1
            textured_tris[terrain_idx]["cross-pool"].extend(
                first + second + third)
        
        # XP water
        if is_overlay: 
            tri_p = array.array("H")
            for n in (n1, n3, n2):  # beware of ordering for orientation !
                node_hash = (n, 0)
                if node_hash in textured_nodes:
                    (idx_dsfpool, pos_in_pool) = textured_nodes[node_hash]
                else:
                    (idx_dsfpool, pos_in_pool) = point_pools.slot(
                        idx_node_to_idx_pool[n] + 2 * pool_nbr)
                    len_textured_nodes += 1
                    textured_nodes[node_hash] = [idx_dsfpool, pos_in_pool]
                    # in some cases we might prefer to use normal shading for
                    # some sea triangles too (albedo continuity with elevation
                    # derived masks)
                    # dsf_pools[idx_dsfpool].extend(node_icoords[5*n:5*n+5])
                    dsf_pools[idx_dsfpool].extend(
                        node_icoords[5 * n : 5 * n + 3]
                    )
                    dsf_pools[idx_dsfpool].extend((32768, 32768))
                    ratio_bathy = BATHY.set_depth_ratio(n, node_is_coast,
                                                        node_bathy, tile, node_scale)
                    ratio_fetch = 1
                    dsf_pools[idx_dsfpool].extend((int(65535 * ratio_fetch),
                                                   int(65535 * ratio_bathy))) 
                tri_p.extend((idx_dsfpool, pos_in_pool))
            if tri_p[0] == tri_p[2] == tri_p[4]:
                textured_tris[0][tri_p[0]].extend(
                    (tri_p[1], tri_p[3], tri_p[5])
                )
            else:
                total_cross_pool += 1
                textured_tris[0]["cross-pool"].extend(tri_p)
    
    # THE MESH OWNS THE WATER: land triangles whose landclass terrain was a
    # water terrain before any land terrain had been seen are emitted now,
    # against the finished local-majority land terrain.  (Counted already;
    # ``force_path`` skips the lookup and the counters.)
    if deferred_water_painted:
        fallback = (
            projected_terrain_counter.most_common(1)[0][0]
            if projected_terrain_counter else "")
        for (n1, n2, n3) in deferred_water_painted:
            emit_physical_default_land(n1, n2, n3, force_path=fallback)
        deferred_water_painted.clear()

    if cliff_on:
        (cliff_tert, tile.cliff_plan) = CLIFF.emit_cliff_overlays(
            tile,
            numpy.asarray(node_coords, dtype=float).reshape(-1, 5)[:nbr_nodes],
            numpy.asarray(tri_idx).reshape(-1, 3)[:nbr_tris],
            numpy.asarray(tri_types)[:nbr_tris],
            node_icoords, idx_node_to_idx_pool, pool_param, point_pools,
            cliff_band, pool_nbr, dico_customzl, textured_tris,
            dico_terrains, overlay_terrains, cliff_arm, patch_tris)
        bTERT += cliff_tert

    # Cold/warm telemetry for the tile time model (read by the engine
    # session when it records this build's step timings).
    tile.textures_total_last_build = len(treated_textures)
    tile.textures_missing_last_build = textures_queued_count[0]

    UI.vprint(1, "-> Encoding of the DSF file")
    UI.vprint(1, "     Final nbr of nodes: " + str(len_textured_nodes))
    UI.vprint(2, "     Final nbr of cross pool tris: " + str(total_cross_pool))

    # Now is time to write our DSF to disk, the exact binary format is 
    # described on the wiki
    dsf_file_name = os.path.join(
        tile.build_dir,
        "Earth nav data",
        FNAMES.long_latlon(tile.lat, tile.lon) + ".dsf",
    )
    
    # The previous generation stays where X-Plane reads it until this build
    # COMPLETES (#598): ``O4_Tile_Utils.activate_dsf`` moves it aside.

    # Note: present code should always choose the first branch.
    if bPROP == b"":
        bPROP = bytes(
            "sim/west\0"
            + str(tile.lon)
            + "\0"
            + "sim/east\0"
            + str(tile.lon + 1)
            + "\0"
            + "sim/south\0"
            + str(tile.lat)
            + "\0"
            + "sim/north\0"
            + str(tile.lat + 1)
            + "\0"
            + "sim/creation_agent\0"
            # Names the builder and its versions (#1226), so the tile
            # says who built it even without its build record.
            + TILELOG.creation_agent()
            + "\0",
            "ascii",
        )
    else:
        bPROP += b"sim/creation_agent\0Patched by Ortho4XP\0"

    # Computation of intermediate and of total length
    size_of_head_atom = 16 + len(bPROP)
    size_of_prop_atom = 8 + len(bPROP)
    # Overflow pools opened during the passes count from here on.
    if len(point_pools) > dsf_pool_nbr:
        UI.vprint(1, "     Point pools past 65,536 points rolled over into",
                  len(point_pools) - dsf_pool_nbr, "overflow pool(s).")
    dsf_pool_nbr = len(point_pools)
    size_of_defn_atom = (
        48 + len(bTERT) + len(bOBJT) + len(bPOLY) + len(bNETW) + len(bDEMN)
    )
    size_of_geod_atom = 8 + len(bGEOD)
    size_of_dems_atom = 8 + len(bDEMS)
    for k in range(dsf_pool_nbr):
        if dsf_pool_length[k] > 0:
            size_of_geod_atom += 21 + dsf_pool_plane[k] * (
                9 + 2 * dsf_pool_length[k]
            )
    UI.vprint(
        2, "     Size of DEFN atom : " + str(size_of_defn_atom) + " bytes."
    )
    UI.vprint(
        2, "     Size of GEOD atom : " + str(size_of_geod_atom) + " bytes."
    )
    f = open(dsf_file_name + ".tmp", "wb")
    f.write(b"XPLNEDSF")
    f.write(struct.pack("<I", 1))

    # Head super-atom
    f.write(b"DAEH")
    f.write(struct.pack("<I", size_of_head_atom))
    f.write(b"PORP")
    f.write(struct.pack("<I", size_of_prop_atom))
    f.write(bPROP)

    # Definitions super-atom
    f.write(b"NFED")
    f.write(struct.pack("<I", size_of_defn_atom))
    f.write(b"TRET")
    f.write(struct.pack("<I", 8 + len(bTERT)))
    f.write(bTERT)
    f.write(b"TJBO")
    f.write(struct.pack("<I", 8 + len(bOBJT)))
    f.write(bOBJT)
    f.write(b"YLOP")
    f.write(struct.pack("<I", 8 + len(bPOLY)))
    f.write(bPOLY)
    f.write(b"WTEN")
    f.write(struct.pack("<I", 8 + len(bNETW)))
    f.write(bNETW)
    f.write(b"NMED")
    f.write(struct.pack("<I", 8 + len(bDEMN)))
    f.write(bDEMN)

    # Geodata super-atom
    f.write(b"DOEG")
    f.write(struct.pack("<I", size_of_geod_atom))
    f.write(bGEOD)
    # Writing the point pools is the longest silent stretch of the encoder
    # (tens of millions of 16-bit words on a dense tile), so the loop
    # reports on the same idiom as the triangle loops above: progress bar,
    # a console line every tenth of the pools, and a red_flag poll on the
    # same milestone.  The bar covers 90 -> 95 %.
    nbr_pools_to_write = int(numpy.count_nonzero(dsf_pool_length))
    pool_step = max(1, nbr_pools_to_write // 10)
    pools_done = 0
    for k in range(dsf_pool_nbr):
        if dsf_pool_length[k] == 0:
            continue
        if pools_done % pool_step == 0:
            UI.progress_bar(
                1, 90 + int(5 * pools_done / nbr_pools_to_write)
            )
            UI.vprint(
                1,
                "     Encoding point pools : "
                + str(pools_done)
                + "/"
                + str(nbr_pools_to_write),
            )
            if UI.red_flag:
                UI.vprint(1, "DSF construction interrupted.")
                return 0
        pools_done += 1
        f.write(b"LOOP")
        f.write(
            struct.pack(
                "<I",
                13
                + dsf_pool_plane[k]
                + 2 * dsf_pool_plane[k] * dsf_pool_length[k],
            )
        )
        f.write(struct.pack("<I", dsf_pool_length[k]))
        f.write(struct.pack("<B", dsf_pool_plane[k]))
        # The pool is an array.array("H") in node-major order; a numpy
        # column view per plane replaces the historical per-word
        # struct.pack loop byte for byte.
        pool = numpy.frombuffer(dsf_pools[k], dtype=numpy.uint16).reshape(
            int(dsf_pool_length[k]), int(dsf_pool_plane[k])
        )
        for l in range(dsf_pool_plane[k]):
            f.write(b"\x00")
            f.write(pool[:, l].astype("<u2", copy=False).tobytes())
    for k in range(dsf_pool_nbr):
        if dsf_pool_length[k] == 0:
            continue
        f.write(b"LACS")
        f.write(struct.pack("<I", 8 + 8 * dsf_pool_plane[k]))
        for l in range(2 * dsf_pool_plane[k]):
            f.write(struct.pack("<f", pool_param[point_pools.geometric[k]][l]))

    UI.progress_bar(1, 95)
    if UI.red_flag:
        UI.vprint(1, "DSF construction interrupted.")
        return 0

    # Since we possibly skipped some pools, and since we possibly
    # get pools from elsewhere, we rebuild a dico
    # which tells the pool position in the dsf of a pool prior
    # to the stripping :

    dico_new_dsf_pool = {}
    new_idx_dsfpool = nbr_dsfpools_yet_in
    for k in range(dsf_pool_nbr):
        if dsf_pool_length[k] != 0:
            dico_new_dsf_pool[k] = new_idx_dsfpool
            new_idx_dsfpool += 1
    # Same mapping as a numpy LUT for the vectorized cross-pool command
    # encoding (only pools with nodes are ever referenced there).
    pool_remap = numpy.zeros(dsf_pool_nbr, dtype=numpy.uint16)
    for k, v in dico_new_dsf_pool.items():
        pool_remap[k] = v

    # Commands atom
    # we first compute its size :
    size_of_cmds_atom = 8 + len(bCMDS)
    for terrain_idx in textured_tris:
        if len(textured_tris[terrain_idx]) == 0:
            continue
        size_of_cmds_atom += 3
        for idx_dsfpool in textured_tris[terrain_idx]:
            if idx_dsfpool != "cross-pool":
                size_of_cmds_atom += 13 + 2 * (
                    len(textured_tris[terrain_idx][idx_dsfpool])
                    + ceil(len(textured_tris[terrain_idx][idx_dsfpool]) / 255)
                )
            else:
                size_of_cmds_atom += 13 + 2 * (
                    len(textured_tris[terrain_idx][idx_dsfpool])
                    + ceil(len(textured_tris[terrain_idx][idx_dsfpool]) / 510)
                )
    UI.vprint(
        2, "     Size of CMDS atom : " + str(size_of_cmds_atom) + " bytes."
    )
    f.write(b"SDMC")  # CMDS header
    f.write(struct.pack("<I", size_of_cmds_atom))  # CMDS length
    f.write(bCMDS)
    # Same reporting idiom as the pool loop above, over the terrains this
    # time (one patch group each); the bar covers 95 -> 98 %.
    nbr_terrains_to_write = sum(
        1 for idx in textured_tris if len(textured_tris[idx]) != 0
    )
    terrain_step = max(1, nbr_terrains_to_write // 10)
    terrains_done = 0
    for terrain_idx in textured_tris:
        if len(textured_tris[terrain_idx]) == 0:
            continue
        if terrains_done % terrain_step == 0:
            UI.progress_bar(
                1, 95 + int(3 * terrains_done / nbr_terrains_to_write)
            )
            UI.vprint(
                1,
                "     Encoding terrain patches : "
                + str(terrains_done)
                + "/"
                + str(nbr_terrains_to_write),
            )
            if UI.red_flag:
                UI.vprint(1, "DSF construction interrupted.")
                return 0
        terrains_done += 1
        # print("terrain_idx = "+str(terrain_idx))
        f.write(struct.pack("<B", 4))  # SET DEFINITION 16
        f.write(struct.pack("<H", terrain_idx))  # TERRAIN INDEX
        flag = (
            1 if terrain_idx not in overlay_terrains else 2
        )  # physical or overlay
        lod = -1 if flag == 1 else tile.overlay_lod
        for idx_dsfpool in textured_tris[terrain_idx]:
            if idx_dsfpool != "cross-pool":
                f.write(struct.pack("<B", 1))  # POOL SELECT
                f.write(
                    struct.pack("<H", dico_new_dsf_pool[idx_dsfpool])
                )  # POOL INDEX

                f.write(struct.pack("<B", 18))  # TERRAIN PATCH FLAGS AND LOD
                f.write(struct.pack("<B", flag))  # FLAG
                f.write(struct.pack("<f", 0))  # NEAR LOD
                f.write(struct.pack("<f", lod))  # FAR LOD

                f.write(
                    _patch_triangle_commands(
                        numpy.frombuffer(
                            textured_tris[terrain_idx][idx_dsfpool],
                            dtype=numpy.uint16,
                        ),
                        23,  # PATCH TRIANGLE
                        255,
                    )
                )
            else:  # idx_dsfpool == 'cross-pool'
                pool_idx_init = textured_tris[terrain_idx][idx_dsfpool][0]
                f.write(struct.pack("<B", 1))  # POOL SELECT
                f.write(
                    struct.pack("<H", dico_new_dsf_pool[pool_idx_init])
                )  # POOL INDEX
                f.write(struct.pack("<B", 18))  # TERRAIN PATCH FLAGS AND LOD
                f.write(struct.pack("<B", flag))  # FLAG
                f.write(struct.pack("<f", 0))  # NEAR LOD
                f.write(struct.pack("<f", lod))  # FAR LOD

                data = numpy.frombuffer(
                    textured_tris[terrain_idx][idx_dsfpool],
                    dtype=numpy.uint16,
                ).reshape(-1, 2)
                pairs = numpy.empty_like(data)
                pairs[:, 0] = pool_remap[data[:, 0]]  # POOL IDX
                pairs[:, 1] = data[:, 1]  # POS_IN_POOL IDX
                f.write(
                    _patch_triangle_commands(
                        pairs.reshape(-1),
                        24,  # PATCH TRIANGLE CROSS-POOL
                        510,
                    )
                )

    # DEMS atom
    if bDEMS != b"":
        f.write(b"SMED")
        f.write(struct.pack("<I", 8 + len(bDEMS)))
        f.write(bDEMS)

    UI.progress_bar(1, 98)
    if UI.red_flag:
        UI.vprint(1, "DSF construction interrupted.")
        return 0

    f.close()

    f = open(dsf_file_name + ".tmp", "rb")
    data = f.read()
    m = hashlib.md5()
    m.update(data)
    md5sum = m.digest()
    f.close()
    f = open(dsf_file_name + ".tmp", "ab")
    f.write(md5sum)
    f.close()
    
    UI.progress_bar(1, 100)
    
    size_of_dsf = (
        28
        + size_of_head_atom
        + size_of_defn_atom
        + size_of_geod_atom
        + size_of_cmds_atom
        + size_of_dems_atom
    )
    UI.vprint(
        1,
        "     DSF file encoded, total size is :",
        size_of_dsf,
        "bytes",
        "(" + UI.human_print(size_of_dsf) + ")",
    )
    if default_terrain_substitutions:
        # Decision 9: one-line summary if any non-projected default terrain
        # had to be replaced by a projected neighbour.
        UI.lvprint(
            1,
            "     WARNING: default_xplane mode substituted a projected "
            "terrain for a non-projected one on "
            + str(default_terrain_substitutions)
            + " land triangle(s).",
        )
    if default_terrain_water_substitutions:
        # THE MESH OWNS THE WATER: the landclass coastline said water where
        # the mesh says land.  Reported, never silent: this count IS the
        # coarseness of X-Plane's coastline against this tile's mesh.
        UI.lvprint(
            1,
            "     Water is a datum: the default landclass named a WATER "
            "terrain on "
            + str(default_terrain_water_substitutions)
            + " LAND triangle(s) (a coarser coastline than the mesh's); "
            "each took the local land terrain instead.",
        )
    return 1


##############################################################################
