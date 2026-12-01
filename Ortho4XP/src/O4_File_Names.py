import json
import os
import re
import sys
import types
from math import floor

import O4_UI_Utils as UI

g2xpl_16_prefix = ""
g2xpl_16_suffix = ""


def is_frozen_app():
    """True when running from a PyInstaller bundle (the packaged app)."""
    return getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")


def resource_path(relative_path):
    """Absolute path to a READ-ONLY bundled resource (Providers, Extents,
    Filters, Utils, ...): inside the PyInstaller bundle when frozen, the
    checkout directory otherwise. Never use this for anything the app
    writes — writes inside a macOS .app bundle break its code signature,
    and a quarantined bundle may be mounted read-only."""
    if is_frozen_app():
        base_path = os.path.join(sys._MEIPASS, 'Ortho4XP_Data')
    else:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)


# ---------------------------------------------------------------------------
# Writable data root: where downloads, caches, built tiles and config live.
#
# Running from a source checkout, this is the checkout directory itself, so
# nothing changes for developers. The packaged app instead asks the user on
# first launch — on EVERY platform — and remembers the answer in a small
# per-user pointer file (the data itself lives wherever the user chose,
# possibly a big external drive; only the pointer lives under the home
# directory).
# ---------------------------------------------------------------------------

data_root_pointer_file = os.path.join(
    os.path.expanduser("~"), ".ortho4xp", "data_root.txt"
)


def default_data_root():
    """Default offered by the packaged app's first-launch folder chooser.

    ``~/XPTerrainBuilderData`` on every platform (owner ruling 2026-08-26).
    Two reasons it is never "next to the app":

    * macOS makes that unreliable outright — Gatekeeper translocation runs
      freshly downloaded apps from a randomized read-only mount.
    * On every platform, keeping the user's data OUT of the app folder makes
      an update a plain folder replacement: the tens of gigabytes of
      imagery, elevation data, caches and built tiles survive untouched.
    """
    return os.path.join(os.path.expanduser("~"), "XPTerrainBuilderData")


def read_data_root_pointer():
    """The remembered data-root choice, or None if never chosen."""
    try:
        with open(data_root_pointer_file, "r", encoding="utf-8") as f:
            path = f.read().strip()
        return path or None
    except OSError:
        return None


def write_data_root_pointer(path):
    """Remember the user's data-root choice for future launches."""
    os.makedirs(os.path.dirname(data_root_pointer_file), exist_ok=True)
    with open(data_root_pointer_file, "w", encoding="utf-8", newline="\n") as f:
        f.write(os.path.abspath(path) + "\n")


def data_root_problem(path):
    """Why ``path`` cannot be the data root (created if missing), or None.

    One probe for every chooser: the Qt first-launch dialog and Settings'
    Data Folder (the Mac app's DataFolderSheet creates the folder too)."""
    if not path:
        return "No folder chosen."
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".ortho4xp_write_test")
        with open(probe, "w", encoding="utf-8", newline="\n") as f:
            f.write("ok")
        os.remove(probe)
    except OSError as error:
        return str(error)
    return None


def remembered_data_root():
    """The data root an app launch adopts without asking, or None.

    ``ORTHO4XP_DATA_ROOT`` when set, else the remembered choice when that
    folder exists (``None`` for an unplugged drive: ask again).  Both apps'
    launches read it, from a source checkout too (#1266); the engine's own
    resolution (:func:`resolve_data_root`) is unchanged."""
    env_root = os.environ.get("ORTHO4XP_DATA_ROOT")
    if env_root:
        return os.path.abspath(env_root)
    pointed = read_data_root_pointer()
    if pointed and os.path.isdir(pointed):
        return pointed
    return None


def resolve_data_root():
    """Precedence: ORTHO4XP_DATA_ROOT environment variable, then (packaged
    app only) the remembered first-launch choice, then the default."""
    env_root = os.environ.get("ORTHO4XP_DATA_ROOT")
    if env_root:
        return os.path.abspath(env_root)
    if is_frozen_app():
        pointed = read_data_root_pointer()
        if pointed:
            return pointed
        return default_data_root()
    return os.path.abspath(".")


# Explicit choice made at runtime (the packaged app's first-launch chooser);
# None means "resolve on each use", which keeps the legacy source-checkout
# behavior of following the current working directory at call time.
_data_root_override = None


def current_data_root():
    if _data_root_override is not None:
        return _data_root_override
    return resolve_data_root()


def data_path(relative_path):
    """Absolute path for WRITABLE app data (downloads, tiles, caches,
    config, logs). Everything lands under the user-chosen data root."""
    return os.path.join(current_data_root(), relative_path)


def airport_index_cache():
    """The offline airport search index (O4_Airport_Index TSV cache).

    Built by the map window from X-Plane's Global Airports apt.dat;
    also read by the bathymetry band's airport-radius gate."""
    return data_path(".airport_index.tsv")


def airport_mod_cache_root():
    """Root of the Ortho4XP-only per-pack sidecar caches
    (``Airport_mod_cache/<pack folder name>/``, user ruling 2026-07-15).

    ``O4_AIRPORT_MOD_CACHE_DIR`` overrides it, for the same reason
    ``O4_DSF_CACHE_DIR`` overrides the DSFTool dump cache below: these are
    fingerprint-keyed DERIVED caches, so a tree whose cache keys drift
    from what the shared corpus is warm for REWRITES them — the class that
    refused a HECA harness build mid-suite on 2026-08-08 (owner ruling
    e9daef5: the shared data repo is not a test scratch dir).

    It overrides only the IMPLICIT root — the case it exists for, where
    ``data_path`` follows the current working directory into a lane's
    mount of the shared repo.  An explicitly chosen data root
    (``set_data_root``, ``ORTHO4XP_DATA_ROOT``) is the more specific
    instruction about where ALL writable data lives, and lifting one
    family out of it would split the root, which is the two-corpora defect
    in miniature.  Nothing is at risk in the trade: a caller that names a
    root has already said where its caches go.

    Resolved AT CALL TIME, never cached at import: with no override, a
    source checkout's ``data_path`` follows the current working directory,
    which is load-bearing legacy behaviour (see
    ``auto_patch.dsf_reader.airport_mod_cache_dir``)."""
    override = os.environ.get("O4_AIRPORT_MOD_CACHE_DIR")
    if override and _data_root_override is None and not os.environ.get(
            "ORTHO4XP_DATA_ROOT"):
        return override
    return data_path("Airport_mod_cache")


def masks_root():
    """Root of the water/coastline mask rasters (``Masks/<tile>/*.png``).

    THE ONE mask-path resolution point: every mask read, write and delete
    reaches the filesystem through :func:`mask_dir` (and through the
    ``Mask_dir`` alias below), and both come from here.  A call site that
    joins its own path onto the data root instead is the defect class this
    accessor exists to remove.

    ``O4_MASKS_DIR`` overrides it, resolved AT CALL TIME, exactly as
    ``O4_AIRPORT_MOD_CACHE_DIR`` and ``O4_DSF_CACHE_DIR`` override the two
    derived caches: a lane's tile build must not mutate everyone's masks.
    THE MEASURED DEFECT (2026-08-12): a HECA lane tile arm refused rc=1
    because ``O4_Mask_Utils.delete_old_masks_in_tile`` ``os.remove``d 16
    SHARED ``Masks/+30+030/+30+031/*.png`` — the shared-repo write guard
    blocked all 16 and the engine swallowed every refusal under a bare
    ``except: pass``.  Every lane tile build on a warm tile refused that
    way.  Owner ruling 2026-08-12b: lane mask writes land lane-local; the
    harness seeds the override copy-on-write from the shared corpus
    (``build_airport.redirect_engine_caches``), so warm reads stay warm
    and the legacy cleanup deletes lane-local clones.

    Read at call time, never captured at import, for the reason the mod
    cache is: a module reload or a ``set_data_root`` recompute must not be
    able to un-redirect a lane.  And as there, an EXPLICITLY chosen data
    root (``set_data_root``, ``ORTHO4XP_DATA_ROOT``) is the more specific
    instruction about where all writable data lives — the packaged app's
    production builds legitimately write the corpus they were pointed at,
    and lifting one family out of a named root would split it.
    """
    override = os.environ.get("O4_MASKS_DIR")
    if override and _data_root_override is None and not os.environ.get(
            "ORTHO4XP_DATA_ROOT"):
        return override
    return data_path("Masks")


# Read-only, shipped with the app.
Provider_dir = resource_path("Providers")
Extent_dir = resource_path("Extents")
Filter_dir = resource_path("Filters")
Utils_dir = resource_path("Utils")

# Writable, live under the data root (values assigned by _apply_data_root).
# Extents/Filters/Providers are read-only EXCEPT the generated layer-mask
# cache, which gets its own writable home below.
Auto_extent_dir = ""
Preview_dir = ""
OSM_dir = ""
# ``Mask_dir`` is deliberately ABSENT from this block: it is served by the
# module ``__getattr__`` below, straight from :func:`masks_root`, so the
# name cannot go stale relative to ``O4_MASKS_DIR``.
Imagery_dir = ""
Elevation_dir = ""
Geotiff_dir = ""
Patch_dir = ""
# ``Tile_dir`` is ABSENT from this block too: it is served by the module
# ``__getattr__`` below from :func:`_tiles_root` (RULINGS 2026-11-12g: the
# World folder is the tiles' home once its migration is done).
Tmp_dir = ""
Overlay_dir = ""
# DSFTool text dumps of default Global Scenery DSFs (used by the
# default-landclass texture modes).  Writable cache — lives under the data
# root so we never write into the X-Plane install or a scenery pack, and
# under O4_DSF_CACHE_DIR when one is set (see _apply_data_root).
Default_dsf_cache_dir = ""


def __getattr__(name):
    """Serve ``Mask_dir`` from :func:`masks_root` at ATTRIBUTE-ACCESS time.

    PEP 562 module ``__getattr__``: it fires only for names normal lookup
    does not find, and ``Mask_dir`` is no longer assigned anywhere.  So
    every existing reader — the two entry points' working-directory
    bootstrap and the app driver's ``getattr(FNAMES, name)`` loop —
    resolves through the one accessor, with no second spelling of the path
    to keep in sync and no window in which the module global says one
    thing and :func:`mask_dir` another.  Assigning the attribute (a test
    monkeypatching it) still shadows this, which is the intended
    monkeypatch semantics.
    """
    if name == "Mask_dir":
        return masks_root()
    if name == "Tile_dir":
        return _tiles_root()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _apply_data_root():
    global Auto_extent_dir, Preview_dir, OSM_dir, Imagery_dir
    global Elevation_dir, Geotiff_dir, Patch_dir, Tmp_dir
    global Overlay_dir, Default_dsf_cache_dir
    Auto_extent_dir = data_path(os.path.join("Extents", "Auto"))
    Preview_dir = data_path("Previews")
    OSM_dir = data_path("OSM_data")
    Imagery_dir = data_path("Orthophotos")
    Elevation_dir = data_path("Elevation_data")
    Geotiff_dir = data_path("Geotiffs")
    Patch_dir = data_path("Patches")
    # A ``Tile_dir`` override (:func:`_tiles_root`) names a folder of the
    # OLD root: a new root drops it, and the computed home serves again.
    globals().pop("Tile_dir", None)
    Tmp_dir = data_path("tmp")
    Overlay_dir = data_path("yOrtho4XP_Overlays")
    # ``O4_DSF_CACHE_DIR`` wins here rather than at the assignment sites:
    # EVERY recompute path (module reload, set_data_root) flows through
    # this function, so a redirect set in the environment survives them by
    # construction.  A session fixture that only assigns the global cannot
    # — a reload silently re-pointed the dump cache at the shared data
    # repo, which is how the suite kept authoring junk directories in
    # everyone's corpus (cycle-8 chore; owner ruling e9daef5).
    Default_dsf_cache_dir = (os.environ.get("O4_DSF_CACHE_DIR")
                             or data_path("Default_DSF_cache"))


_apply_data_root()


# ---------------------------------------------------------------------------
# The tiles' home (owner RULINGS 2026-11-12g/h): once the World folder's
# migration has left nothing to move (``o4_engine.world_home``), every build
# folder lives in ``<World pack>/XPTerrainBuilder_tiles`` and the packages
# in ``<World pack>/XPTerrainBuilder_packages``.  The data folder keeps only
# the POINTER naming the World pack (disposable: the next start writes it
# again).  THE ONE RESOLUTION POINT is :func:`_tiles_root`.
# ---------------------------------------------------------------------------
WORLD_HOME_POINTER = "world_home.json"
WORLD_TILES_DIR = "XPTerrainBuilder_tiles"
WORLD_PACKAGES_DIR = "XPTerrainBuilder_packages"
_HOME_CACHE: dict = {}


def world_home_pointer():
    """The pointer file (``<data root>/world_home.json``).
    ``O4_WORLD_HOME_POINTER`` overrides it, read AT CALL TIME, with the
    precedence of ``O4_REBUILD_CACHE_DIR`` (:func:`rebuild_root`): an
    explicitly chosen data root wins.  The test session points it at a
    file of each test's own (``tests/conftest.py``)."""
    override = os.environ.get("O4_WORLD_HOME_POINTER")
    if override and _data_root_override is None and not os.environ.get(
            "ORTHO4XP_DATA_ROOT"):
        return override
    return data_path(WORLD_HOME_POINTER)


def world_home():
    """The World pack the data folder's pointer names as the tiles' home,
    or ``""`` (no pointer, or its tiles folder is gone).  Read at call
    time; the pointer is re-read only when it changes."""
    path = world_home_pointer()
    try:
        stamp = os.stat(path).st_mtime_ns
    except OSError:
        return ""
    if _HOME_CACHE.get("key") != (path, stamp):
        try:
            import json
            with open(path, encoding="utf-8") as handle:
                world = str(json.load(handle).get("world_dir") or "")
        except (OSError, ValueError, AttributeError):
            world = ""
        _HOME_CACHE.update(key=(path, stamp), world=world)
    world = _HOME_CACHE["world"]
    if world and os.path.isdir(os.path.join(world, WORLD_TILES_DIR)):
        return world
    return ""


def _tiles_root():
    """Where tile build folders live: the World home's tiles folder, else
    ``<data root>/Tiles`` (``Tile_dir`` is served from here).

    THE ONE OVERRIDE HOOK: an assigned ``Tile_dir`` (``FNAMES.Tile_dir =
    folder`` or ``monkeypatch.setattr(FNAMES, "Tile_dir", folder)``) is
    held in the module dict, which attribute lookup finds before the
    module ``__getattr__``, and is honoured here too, so every reader —
    ``FNAMES.Tile_dir``, :func:`build_dir`, this function — sees one
    folder.  Deleting it (a monkeypatch undo) restores the computed home;
    :func:`set_data_root` drops it (:class:`_FileNamesModule`)."""
    override = globals().get("Tile_dir")
    if override:
        return override
    world = world_home()
    if world:
        return os.path.join(world, WORLD_TILES_DIR)
    return data_path("Tiles")


class _FileNamesModule(types.ModuleType):
    """This module's type: it keeps the ``Tile_dir`` override hook
    (:func:`_tiles_root`) exact under both monkeypatch undo styles.

    * pytest >= 9.2 undoes ``monkeypatch.setattr(FNAMES, "Tile_dir", x)``
      by DELETING the dict entry (it records the dict's own value, and a
      computed ``Tile_dir`` has none); a :func:`set_data_root` in between
      has already dropped it, so deleting an absent override is a no-op.
    * older pytest undoes it by ASSIGNING the value it read, the computed
      home: assigning the computed home is no override (it would pin that
      folder after the World home or the data root moves)."""

    def __setattr__(self, name, value):
        if name == "Tile_dir":
            self.__dict__.pop("Tile_dir", None)
            if value == _tiles_root():
                return
        super().__setattr__(name, value)

    def __delattr__(self, name):
        if name == "Tile_dir" and name not in self.__dict__:
            return
        super().__delattr__(name)


sys.modules[__name__].__class__ = _FileNamesModule


def set_data_root(path):
    """Point all writable directories at a new data root.

    Must be called before any module that captures these paths at import
    time (O4_Config_Utils, the GUIs) is imported — the packaged app's
    first-launch chooser runs before those imports for exactly this reason.
    """
    global _data_root_override
    _data_root_override = os.path.abspath(path)
    _apply_data_root()


##############################################################################
def short_latlon(lat, lon):
    strlat = "{:+.0f}".format(lat).zfill(3)
    strlon = "{:+.0f}".format(lon).zfill(4)
    return strlat + strlon


def tile_record_path(build_dir, lat, lon, kind):
    """A tile-scoped JSON record beside the tile config:
    ``<build_dir>/Ortho4XP_<+LL+LLL>_<kind>.json``.  Tile-scoped by name
    because a grouped build directory is shared by several tiles."""
    return os.path.join(
        build_dir, "Ortho4XP_" + short_latlon(lat, lon) + "_" + kind + ".json")


# ---------------------------------------------------------------------------
# Rebuild data (owner RULINGS 2026-11-10d (4)): a tile's build intermediates
# — the ``Data<tile>.*`` files (.node/.poly/.alt/.mesh/.apt/... ), the step
# record, the vector step's sidecars, the tile cfg's backup — live in a
# per-tile REBUILD CACHE under the data folder, not in the installed tile
# folder, which holds only what X-Plane reads (``Earth nav data``,
# ``terrain``, ``textures``) and the small records the apps read for tile
# info (the tile cfg, the imagery and unpatched-airport records, the build
# logs).
#
# THE ONE RESOLUTION POINT is :func:`rebuild_path`: every reader and writer
# of a rebuild file names it through here (``mesh_file``, ``alt_file``, ...
# below).  The tile folder names its cache in a small POINTER record
# (:func:`rebuild_pointer_path`), so a reader in any tree, given only the
# tile folder, finds the same files; a folder with no pointer (a tile
# built before 10d, or by another tool) keeps its files where they are, and
# a file the cache does not hold yet is read where an old build left it
# (the read-old-path fallback).  ``O4_Rebuild_Cache`` claims the cache at
# the start of a build and moves old files into it.
# ---------------------------------------------------------------------------
REBUILD_CACHE_DIR = "Rebuild_cache"
#: the pointer record's kind (:func:`tile_record_path`)
REBUILD_POINTER_KIND = "rebuild"
REBUILD_POINTER_SCHEMA = "o4.rebuild_pointer/1"


def rebuild_root():
    """Root of the per-tile rebuild caches (``<data root>/Rebuild_cache``).

    ``O4_REBUILD_CACHE_DIR`` overrides it, read AT CALL TIME, with the
    precedence of ``O4_MASKS_DIR`` (:func:`masks_root`): an explicitly
    chosen data root wins.  The test session points it at a temporary
    folder (``tests/conftest.py``)."""
    override = os.environ.get("O4_REBUILD_CACHE_DIR")
    if override and _data_root_override is None and not os.environ.get(
            "ORTHO4XP_DATA_ROOT"):
        return override
    return data_path(REBUILD_CACHE_DIR)


def path_key(path):
    """``path`` as one spelling per file: links resolved, case folded where
    the file system folds it -- for comparing two paths, never opening."""
    return os.path.normcase(os.path.realpath(path))


def rebuild_pointer_path(build_dir, lat, lon):
    """The tile folder's record naming its rebuild cache
    (``Ortho4XP_<tile>_rebuild.json``)."""
    return tile_record_path(build_dir, lat, lon, REBUILD_POINTER_KIND)


def rebuild_dir(build_dir, lat, lon):
    """The rebuild cache the tile folder names, or ``None`` (no pointer,
    an unreadable one, or one into a data folder that is gone).  The
    cache folder is made again when only it is missing (a cleanup may
    prune an emptied folder)."""
    if not build_dir:
        return None
    cache = read_json_dict(rebuild_pointer_path(build_dir, lat, lon)).get(
        "cache")
    if not isinstance(cache, str) or not os.path.isabs(cache):
        return None
    if not os.path.isdir(cache):
        if not os.path.isdir(os.path.dirname(cache)):
            return None
        try:
            os.makedirs(cache, exist_ok=True)
        except OSError:
            return None
    return cache


def rebuild_path(build_dir, lat, lon, name):
    """Where the tile's rebuild file ``name`` is read and written.

    In the cache the tile folder names; but a file only an old build left
    in the tile folder is read there until it is moved (the fallback), and
    a tile folder with no cache keeps its files."""
    legacy = os.path.join(build_dir, name)
    cache = rebuild_dir(build_dir, lat, lon)
    if cache is None:
        return legacy
    moved = os.path.join(cache, name)
    if not os.path.exists(moved) and os.path.exists(legacy):
        return legacy
    return moved


def read_json_dict(path):
    """A JSON object from ``path``, or ``{}`` — NEVER raises: a missing or
    garbled record means "nothing recorded"."""
    try:
        with open(path, encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


# The reader half of :func:`short_latlon` ("+48-006").  One spelling, one
# parser: the Qt map's persisted selection and the engine's patch commands
# both read tile keys through it.
_TILE_KEY_RE = re.compile(r"^[+-]\d{2}[+-]\d{3}$")


def parse_tile_key(key):
    """(lat, lon) from a canonical tile key, or None.

    Strict on both shape and range: anything that is not a well-formed
    on-globe key is refused here so callers restoring stored keys can
    simply drop what does not parse.
    """
    if not isinstance(key, str) or not _TILE_KEY_RE.match(key):
        return None
    lat, lon = int(key[:3]), int(key[3:])
    if not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
        return None
    return (lat, lon)


def round_latlon(lat, lon):
    strlatround = "{:+.0f}".format(floor(lat / 10) * 10).zfill(3)
    strlonround = "{:+.0f}".format(floor(lon / 10) * 10).zfill(4)
    return strlatround + strlonround


def long_latlon(lat, lon):
    strlat = "{:+.0f}".format(lat).zfill(3)
    strlon = "{:+.0f}".format(lon).zfill(4)
    strlatround = "{:+.0f}".format(floor(lat / 10) * 10).zfill(3)
    strlonround = "{:+.0f}".format(floor(lon / 10) * 10).zfill(4)
    return os.path.join(strlatround + strlonround, strlat + strlon)


def hem_latlon(lat, lon):
    hemisphere = "N" if lat >= 0 else "S"
    greenwichside = "E" if lon >= 0 else "W"
    return (
        hemisphere
        + "{:.0f}".format(abs(lat)).zfill(2)
        + greenwichside
        + "{:.0f}".format(abs(lon)).zfill(3)
    )


##############################################################################
def tile_dir(lat, lon):
    return "zOrtho4XP_" + short_latlon(lat, lon)


def build_dir(lat, lon, custom_build_dir):
    if not custom_build_dir:
        return os.path.join(_tiles_root(), tile_dir(lat, lon))
    elif custom_build_dir.endswith(("/", "\\")):
        return os.path.join(custom_build_dir[:-1], tile_dir(lat, lon))
    else:
        return custom_build_dir


def normalize_custom_build_dir(lat: int, lon: int,
                               custom_build_dir: str) -> str:
    """Return ``custom_build_dir`` in the form ``Tile.__init__`` expects.

    ``Tile`` treats a non-empty ``custom_build_dir`` WITHOUT a trailing
    separator as ``grouped=True``: the path is used verbatim as the build
    directory and every 3x3-neighbor lookup (``select_neighbor_meshes``,
    ``record_water_tris``) then searches that SAME directory for neighbor
    meshes.  Headless callers naturally pass the tile's own build
    directory (".../zOrtho4XP_+36-008"), which flips them into grouped
    mode and silently loses all cross-tile neighbor data — mask seams at
    every tile edge.  The intended per-tile-subdirectory mode is the
    PARENT directory with a trailing separator (what the Qt GUI passes).

    Normalization rules:

    * empty stays empty (default ``Tiles/`` layout);
    * a path whose last component is exactly ``tile_dir(lat, lon)``
      (with or without a trailing separator) is rewritten to its parent
      with a trailing ``os.sep``;
    * a path whose last component names a DIFFERENT tile's
      ``zOrtho4XP_+XX+YYY`` directory raises ``ValueError`` — that is
      always a caller mix-up, never a grouped directory name;
    * anything else is returned unchanged (intentional grouped mode, or
      an already-correct parent directory with trailing separator).
    """
    if not custom_build_dir:
        return custom_build_dir
    stripped = custom_build_dir.rstrip("/\\")
    basename = os.path.basename(stripped)
    if basename == tile_dir(lat, lon):
        parent = os.path.dirname(stripped)
        return (parent if parent else ".") + os.sep
    if re.fullmatch(r"zOrtho4XP_[+-]\d{2}[+-]\d{3}", basename):
        raise ValueError(
            "custom_build_dir %r is the build directory of tile %s, not "
            "of the requested tile %s (%s); pass the parent directory "
            "with a trailing separator, or the requested tile's own "
            "directory" % (
                custom_build_dir, basename[len("zOrtho4XP_"):],
                short_latlon(lat, lon), tile_dir(lat, lon),
            )
        )
    return custom_build_dir


def osm_dir(lat, lon):
    return os.path.join(OSM_dir, long_latlon(lat, lon))


def mask_dir(lat, lon):
    return os.path.join(masks_root(), long_latlon(lat, lon))


def patch_dir(lat, lon):
    return os.path.join(Patch_dir, long_latlon(lat, lon))


# Patch file names (``Patches/<10 deg>/<1 deg>/``).  The auto patch is
# ``<ICAO>_auto.patch.osm``; any other ``*.patch.osm`` is a MANUAL patch of
# the ICAO before its first ``_`` and replaces the auto patch (the build's
# ``include_patches``, the driver's skip and the patch editor all read
# names through these, never a spelling of their own).
PATCH_SUFFIX = ".patch.osm"
AUTO_PATCH_SUFFIX = "_auto" + PATCH_SUFFIX


def auto_patch_name(icao):
    """``<ICAO>_auto.patch.osm``."""
    return str(icao).upper() + AUTO_PATCH_SUFFIX


def edited_patch_name(icao):
    """``<ICAO>_edited.patch.osm`` — the patch editor's own manual patch."""
    return str(icao).upper() + "_edited" + PATCH_SUFFIX


def patch_file_icao(fname):
    """The ICAO a ``*.patch.osm`` file name covers (upper-cased prefix
    before the first ``_``), or None for a name that is not a patch."""
    if not fname.endswith(PATCH_SUFFIX):
        return None
    return fname[: -len(PATCH_SUFFIX)].split("_")[0].upper()


def is_manual_patch_name(fname):
    """True for a ``*.patch.osm`` name that is not an auto patch."""
    return fname.endswith(PATCH_SUFFIX) and AUTO_PATCH_SUFFIX not in fname


def manual_patch_icaos_in(directory):
    """The ICAOs a patch directory covers by hand: every APPLIED manual
    ``*.patch.osm`` file's ICAO (``O4_Custom_Patch_Use``: a custom patch
    whose airport uses "Our auto patch" is kept, not applied; #2179), plus
    every sub-directory's name."""
    import O4_Custom_Patch_Use as CUSTOM_USE

    out = set()
    if not os.path.isdir(directory):
        return out
    out.update(patch_file_icao(f)
               for f in CUSTOM_USE.applied_manual_files(directory))
    for fname in os.listdir(directory):
        if os.path.isdir(os.path.join(directory, fname)):
            out.add(fname.upper())
    return out


def _data_file(tile, suffix):
    """The tile's ``Data<tile><suffix>`` rebuild file (:func:`rebuild_path`)."""
    return rebuild_path(tile.build_dir, tile.lat, tile.lon,
                        "Data" + short_latlon(tile.lat, tile.lon) + suffix)


def _iterated(tile, extension):
    """``.N<extension>`` on a refining run (``iterate`` N), else the bare
    extension."""
    return ("." + str(tile.iterate) if tile.iterate else "") + extension


def input_node_file(tile):
    return _data_file(tile, _iterated(tile, ".node"))


def input_poly_file(tile):
    return _data_file(tile, _iterated(tile, ".poly"))


def output_node_file(tile):
    return _data_file(tile, "." + str(tile.iterate + 1) + ".node")


def output_ele_file(tile):
    return _data_file(tile, "." + str(tile.iterate + 1) + ".ele")


def alt_file(tile):
    return _data_file(tile, _iterated(tile, ".alt"))


def rock_heights_file(tile):
    """The coast rocks' own heights (``O4_Rock_Mesh``): the vector step
    writes them for a tile that draws a rock, the mesh step reads them."""
    return _data_file(tile, ".rock_heights.json")


def alt_unfill_file(tile):
    """The ``.alt``'s sidecar of the terrain composites' planes and fills
    (#2077 round 2 R2, ``auto_patch.terrain_cut_stage.write_unfill``): the
    mesh step levels the water from the raster without them."""
    return alt_file(tile) + ".unfill.npz"


def apt_file(tile):
    return _data_file(tile, ".apt")


def weight_file(tile):
    return _data_file(tile, ".weight")


def mesh_file(build_dir, lat, lon):
    return rebuild_path(build_dir, lat, lon,
                        "Data" + short_latlon(lat, lon) + ".mesh")


def dsf_file(build_dir, lat, lon):
    return os.path.join(
        build_dir, "Earth nav data", long_latlon(lat, lon) + ".dsf"
    )




##############################################################################

##############################################################################
def preview(lat, lon, zoomlevel, provider_code):
    return os.path.join(
        Preview_dir,
        short_latlon(lat, lon) + "_" + provider_code + str(zoomlevel) + ".jpg",
    )


##############################################################################

##############################################################################
def custom_coastline(lat, lon):
    return os.path.join(
        OSM_dir,
        long_latlon(lat, lon),
        short_latlon(lat, lon) + "_custom_coastline.osm.bz2",
    )


def custom_coastline_dir(lat, lon):
    return os.path.join(OSM_dir, long_latlon(lat, lon), "custom_coastline")


def custom_water(lat, lon):
    return os.path.join(
        OSM_dir,
        long_latlon(lat, lon),
        short_latlon(lat, lon) + "_custom_water.osm.bz2",
    )


def custom_water_dir(lat, lon):
    return os.path.join(OSM_dir, long_latlon(lat, lon), "custom_water")


def osm_cached(lat, lon, cached_suffix):
    return os.path.join(
        OSM_dir,
        long_latlon(lat, lon),
        short_latlon(lat, lon) + "_" + cached_suffix + ".osm.bz2",
    )


def osm_old_cached(lat, lon, query):
    subtags = query.split('"')
    return os.path.join(
        OSM_dir,
        long_latlon(lat, lon),
        short_latlon(lat, lon)
        + "_"
        + subtags[0][0:-1]
        + "_"
        + subtags[1]
        + "_"
        + subtags[3]
        + ".osm",
    )


##############################################################################
def base_file_name(lat, lon):
    return os.path.join(
        Elevation_dir, round_latlon(lat, lon), hem_latlon(lat, lon)
    )


##############################################################################

##############################################################################
def elevation_data(source, lat, lon):
    if source == "View":
        return base_file_name(lat, lon) + ".hgt"
    elif source == "SRTM":
        return base_file_name(lat, lon) + "_SRTMv3.hgt"
    elif source == "ALOS":
        return base_file_name(lat, lon) + "_ALOS3W30.tif"
    elif source == "NED1/3":
        return base_file_name(lat, lon) + "_NED13.tif"
    elif source == "NED1":
        return base_file_name(lat, lon) + "_NED1.tif"
    elif source == "SONNY1":
        return base_file_name(lat, lon) + "_SONNY1.hgt"
##############################################################################

##############################################################################
def airport_inset_directory(lat, lon):
    """Directory holding the fetched airport elevation insets for a tile.

    Lives under the same ``Elevation_data/<block>/`` tree as every other
    cached elevation artefact, e.g.
    ``Elevation_data/+30-090/N36W087_airport_insets/``.
    """
    return os.path.join(
        Elevation_dir,
        round_latlon(lat, lon),
        hem_latlon(lat, lon) + "_airport_insets",
    )


def airport_inset_index(lat, lon):
    """The per-tile discovery index (including negative results)."""
    return os.path.join(airport_inset_directory(lat, lon), "index.json")


def airport_inset_dem(lat, lon, icao, provider_code):
    """The warped EPSG:4326 float32 GeoTIFF for one airport and provider.

    ``provider_code`` is the lower-cased ``.elv`` definition code so cache
    keys survive access-strategy refactors, e.g. ``KBNA_usgs3dep.tif``.
    """
    return os.path.join(
        airport_inset_directory(lat, lon),
        icao + "_" + provider_code.lower() + ".tif",
    )


def airport_inset_provenance(lat, lon, icao, provider_code):
    """The provenance sidecar accompanying an airport inset GeoTIFF."""
    return os.path.join(
        airport_inset_directory(lat, lon),
        icao + "_" + provider_code.lower() + ".json",
    )


#: Directory-name suffix of the per-tile approach-ring cell cache.  The
#: harness write guard maps a relpath whose second component ends in this
#: to the ``rings`` refresh scope, so the spelling lives in ONE place.
APPROACH_RING_DIR_SUFFIX = "_approach_rings"


def tile_overlay_directory(lat, lon):
    """Directory holding the tile-wide elevation-level overlays for a tile.

    Sibling of the airport-inset cache, e.g.
    ``Elevation_data/+30-090/N36W087_tile_overlay/``.
    """
    return os.path.join(
        Elevation_dir,
        round_latlon(lat, lon),
        hem_latlon(lat, lon) + "_tile_overlay",
    )


def tile_overlay_index(lat, lon):
    """The per-tile overlay discovery index (including negative results)."""
    return os.path.join(tile_overlay_directory(lat, lon), "index.json")


def _resolution_token(target_resolution_m):
    """``10.29`` for 10.29 m -- the cache stem's resolution component."""
    return ("%.2f" % float(target_resolution_m)).rstrip("0").rstrip(".")


def _tile_overlay_stem(provider_code, target_resolution_m):
    """Cache stem keyed by provider and warp resolution, e.g.
    ``usgs3dep_10.29m`` — changing the elevation level changes the target
    resolution and therefore the cache key."""
    return (
        provider_code.lower()
        + "_"
        + _resolution_token(target_resolution_m)
        + "m"
    )


#: Characters kept in a ladder-rung filename token; every other run of
#: characters becomes one separator (``1/3 arc-second`` -> ``1-3-arc-second``).
RUNG_TOKEN_KEEP = "abcdefghijklmnopqrstuvwxyz0123456789."
#: The separator a rung label's punctuation and whitespace collapses to.
RUNG_TOKEN_SEPARATOR = "-"


def rung_path_token(rung_label):
    """Filename-safe token for a resolution-ladder rung label.

    A graded cell (an approach ring, a coastline band cell) is fetched
    from the ladder RUNG whose native resolution is at most the cell's
    class (owner RULINGS 2026-10-02f), so the rung is part of WHAT the
    cached raster is: ``1/3 arc-second`` -> ``1-3-arc-second``.  Returns
    ``""`` for an empty label (no rung folded into the stem).
    """
    if not rung_label:
        return ""
    token = []
    previous_separator = False
    for character in str(rung_label).strip().lower():
        if character in RUNG_TOKEN_KEEP:
            token.append(character)
            previous_separator = False
        elif not previous_separator:
            token.append(RUNG_TOKEN_SEPARATOR)
            previous_separator = True
    return "".join(token).strip(RUNG_TOKEN_SEPARATOR)


def _graded_cell_stem(provider_code, target_resolution_m, rung_token=None):
    """Cache stem of one graded 0.1 degree cell: provider, RUNG, class.

    The rung token sits between the provider and the warp resolution
    (``usgs3dep_1-3-arc-second_10.29m``).  A cell fetched under the old
    no-ladder rule carries no rung token, so it is simply NOT the planned
    file -- it reads COLD and ``--refresh-data rings`` re-fetches it
    (owner RULINGS 2026-10-02f; the mechanism spec section 5 already uses
    for a changed provider set).
    """
    if not rung_token:
        return _tile_overlay_stem(provider_code, target_resolution_m)
    return (
        provider_code.lower()
        + "_"
        + rung_token
        + "_"
        + _resolution_token(target_resolution_m)
        + "m"
    )


def tile_overlay_dem(lat, lon, provider_code, target_resolution_m):
    """The warped EPSG:4326 float32 GeoTIFF covering the whole tile."""
    return os.path.join(
        tile_overlay_directory(lat, lon),
        _tile_overlay_stem(provider_code, target_resolution_m) + ".tif",
    )


def tile_overlay_provenance(lat, lon, provider_code, target_resolution_m):
    """The provenance sidecar accompanying a tile-wide overlay GeoTIFF."""
    return os.path.join(
        tile_overlay_directory(lat, lon),
        _tile_overlay_stem(provider_code, target_resolution_m) + ".json",
    )


def coastline_band_directory(lat, lon):
    """Directory holding the coastline lidar band cells for a tile, e.g.
    ``Elevation_data/+30-090/N36W087_coastline_band/``."""
    return os.path.join(
        Elevation_dir,
        round_latlon(lat, lon),
        hem_latlon(lat, lon) + "_coastline_band",
    )


def coastline_band_index(lat, lon):
    """The band stamp: chosen grid factor + per-cell fetch outcomes."""
    return os.path.join(coastline_band_directory(lat, lon), "index.json")


def coastline_band_cell_dem(
    lat, lon, cell_column, cell_row, provider_code, target_resolution_m,
    rung_token=None,
):
    """One warped band cell, keyed by cell indices, provider, LADDER RUNG
    and warp resolution, e.g. ``cell_03_07_usgs3dep_1-3-arc-second_10.29m
    .tif``."""
    return os.path.join(
        coastline_band_directory(lat, lon),
        _graded_cell_name(cell_column, cell_row, provider_code,
                          target_resolution_m, rung_token),
    )


def _graded_cell_name(cell_column, cell_row, provider_code,
                      target_resolution_m, rung_token):
    """``cell_03_07_<graded stem>.tif`` -- every graded cell cache's name."""
    return (
        "cell_%02d_%02d_" % (cell_column, cell_row)
        + _graded_cell_stem(provider_code, target_resolution_m, rung_token)
        + ".tif"
    )


def tile_overlay_cell_dem(
    lat, lon, cell_column, cell_row, provider_code, target_resolution_m,
    rung_token=None,
):
    """One 0.1 degree cell of a CELLULAR tile-wide overlay (a border tile,
    owner RULINGS 2026-11-27e), named like a band cell, in the overlay
    directory."""
    return os.path.join(
        tile_overlay_directory(lat, lon),
        _graded_cell_name(cell_column, cell_row, provider_code,
                          target_resolution_m, rung_token),
    )


def tile_overlay_cells_vrt(lat, lon, target_resolution_m):
    """The virtual mosaic of a cellular tile overlay's cells (the bake
    input), keyed by warp resolution like the single-raster overlay."""
    return os.path.join(
        tile_overlay_directory(lat, lon),
        "cells_" + _resolution_token(target_resolution_m) + "m.vrt",
    )


def coastline_band_vrt(lat, lon, provider_code):
    """The virtual mosaic of every fetched band cell (the bake input)."""
    return os.path.join(
        coastline_band_directory(lat, lon),
        "band_" + provider_code.lower() + ".vrt",
    )


def approach_ring_directory(lat, lon):
    """Directory holding the approach-graded elevation ring cells of a tile,
    e.g. ``Elevation_data/+30-110/N39W107_approach_rings/``.

    Its own directory, NOT the airport inset cache: rings are base terrain
    (approach-graded-elevation-rings-spec §5), and a ring raster inside
    ``_airport_insets/`` would be judged as an inset by the re-cut rule,
    the ARP sanity read, the witness and the census.
    """
    return os.path.join(
        Elevation_dir,
        round_latlon(lat, lon),
        hem_latlon(lat, lon) + APPROACH_RING_DIR_SUFFIX,
    )


def approach_ring_index(lat, lon):
    """The ring stamp: the plan + per-cell fetch outcomes and negatives."""
    return os.path.join(approach_ring_directory(lat, lon), "index.json")


def approach_ring_cell_dem(
    lat, lon, cell_column, cell_row, provider_code, target_resolution_m,
    rung_token=None,
):
    """One warped ring cell, keyed like the coastline band's cells, e.g.
    ``cell_03_07_usgs3dep_1-3-arc-second_10.29m.tif`` -- deliberately the
    SAME stem, so a cell already fetched for the band is reused by stem
    (spec §5), the ladder rung included (RULINGS 2026-10-02f: both plans
    fetch a cell of this class from the same rung, so a cell shared by
    reference is the same raster)."""
    return os.path.join(
        approach_ring_directory(lat, lon),
        _graded_cell_name(cell_column, cell_row, provider_code,
                          target_resolution_m, rung_token),
    )


def approach_ring_cell_provenance(
    lat, lon, cell_column, cell_row, provider_code, target_resolution_m,
    rung_token=None,
):
    """The per-cell fetch provenance sidecar beside the ring cell raster."""
    return os.path.splitext(
        approach_ring_cell_dem(
            lat, lon, cell_column, cell_row, provider_code,
            target_resolution_m, rung_token,
        )
    )[0] + ".json"


def bathymetry_band_directory(lat, lon):
    """Directory holding the coastal bathymetry band cells for a tile, e.g.
    ``Elevation_data/+20-160/N21W160_bathymetry_band/``."""
    return os.path.join(
        Elevation_dir,
        round_latlon(lat, lon),
        hem_latlon(lat, lon) + "_bathymetry_band",
    )


def bathymetry_band_index(lat, lon):
    """The bathymetry band stamp: provider + per-cell fetch outcomes."""
    return os.path.join(bathymetry_band_directory(lat, lon), "index.json")


def bathymetry_band_cell(
    lat, lon, cell_column, cell_row, provider_code, target_resolution_m
):
    """One warped bathymetry band cell, keyed like the coastline band's,
    e.g. ``cell_03_07_cudemhawaii_10.0m.tif``."""
    return os.path.join(
        bathymetry_band_directory(lat, lon),
        "cell_%02d_%02d_" % (cell_column, cell_row)
        + _tile_overlay_stem(provider_code, target_resolution_m)
        + ".tif",
    )


def bathymetry_band_vrt(lat, lon, provider_code):
    """The virtual mosaic of every fetched bathymetry band cell."""
    return os.path.join(
        bathymetry_band_directory(lat, lon),
        "band_" + provider_code.lower() + ".vrt",
    )


def inset_water(lat, lon):
    """The per-tile airport-inset water supplement: hydro-flat basins
    detected in the lidar insets, written as an OSM fragment and merged
    ADDITIVELY into the water layer by ``include_water`` (it never
    replaces the Overpass/custom water — unlike ``custom_water``).
    Lives beside the inset GeoTIFFs it is derived from, so cache
    invalidation follows the rasters."""
    return os.path.join(
        airport_inset_directory(lat, lon),
        short_latlon(lat, lon) + "_inset_water.osm.bz2",
    )


##############################################################################

##############################################################################
def generic_tif(lat, lon):
    return base_file_name(lat, lon) + ".tif"


##############################################################################

##############################################################################
def viewfinderpanorama(lat, lon):
    return base_file_name(lat, lon) + ".hgt"


##############################################################################

##############################################################################

##############################################################################
def legacy_mask(m_til_x_left, m_til_y_top):
    return str(m_til_y_top) + "_" + str(m_til_x_left) + ".png"

def distance_mask(m_til_x_left, m_til_y_top):
    return str(m_til_y_top) + "_" + str(m_til_x_left) + "_dist.png"


def mask_file(til_x_left, til_y_top, zoomlevel, provider_code):
    return (
        str(til_y_top) + "_" + str(til_x_left) + "_ZL" + str(zoomlevel) + ".png"
    )


def airport_fade_mask_name(til_x_left, til_y_top, zoomlevel, provider_code):
    """Grayscale fade mask accompanying an orthophoto texture tile in
    ``airport_ortho`` texture mode (see ``docs/specs/texture-mode-spec.md``).

    Georeferenced identically to the DDS
    (``dds_file_name_from_attributes``) it fades; the ``_airport_fade`` suffix
    keeps it distinct from the sea/distance masks (``mask_file`` /
    ``distance_mask``), which share the same texture directory.
    """
    return (
        str(til_y_top)
        + "_"
        + str(til_x_left)
        + "_"
        + provider_code
        + str(zoomlevel)
        + "_airport_fade.png"
    )


##############################################################################

##############################################################################
def jpeg_file_name_from_attributes(
    til_x_left, til_y_top, zoomlevel, provider_code
):
    if provider_code == "g2xpl_16":
        file_name = (
            g2xpl_16_prefix
            + str(zoomlevel)
            + "_"
            + str(til_x_left)
            + "_"
            + str(2 ** zoomlevel - 16 - til_y_top)
            + g2xpl_16_suffix
            + ".jpg"
        )
    else:
        file_name = (
            str(til_y_top)
            + "_"
            + str(til_x_left)
            + "_"
            + provider_code
            + str(zoomlevel)
            + ".jpg"
        )
    return file_name


##############################################################################

##############################################################################
def jpeg_file_dir_from_attributes(lat, lon, zoomlevel, provider):
    if not provider:
        file_dir = "."
    elif provider["imagery_dir"] == "normal":
        file_dir = os.path.join(
            Imagery_dir,
            short_latlon(lat, lon),
            provider["code"] + "_" + str(zoomlevel),
        )
    elif provider["imagery_dir"] == "grouped":
        file_dir = os.path.join(
            Imagery_dir,
            long_latlon(lat, lon),
            provider["code"] + "_" + str(zoomlevel),
        )
    elif provider["imagery_dir"] == "code":
        file_dir = os.path.join(
            Imagery_dir,
            provider["code"],
            provider["code"] + "_" + str(zoomlevel),
        )
    else:
        file_dir = os.path.join(
            Imagery_dir,
            provider["imagery_dir"],
            provider["code"] + "_" + str(zoomlevel),
        )
    return file_dir


##############################################################################

##############################################################################
def dds_file_name_from_attributes(
    til_x_left, til_y_top, zoomlevel, provider_code, file_ext="dds"
):
    if provider_code == "g2xpl_16":
        file_name = (
            g2xpl_16_prefix
            + str(zoomlevel)
            + "_"
            + str(til_x_left)
            + "_"
            + str(2 ** zoomlevel - 16 - til_y_top)
            + g2xpl_16_suffix
            + "."
            + file_ext
        )
    else:
        file_name = (
            str(til_y_top)
            + "_"
            + str(til_x_left)
            + "_"
            + provider_code
            + str(zoomlevel)
            + "."
            + file_ext
        )
    return file_name


##############################################################################

##############################################################################
def geotiff_file_name_from_attributes(
    til_x_left, til_y_top, zoomlevel, provider_code
):
    return (
        str(til_y_top)
        + "_"
        + str(til_x_left)
        + "_"
        + provider_code
        + str(zoomlevel)
        + "-WGS84.tif"
    )


##############################################################################


#: The road clamp pass's own measurement, beside the tile it describes
#: (written by ``O4_Vector_Map``, read by ``O4_Mesh_Utils``).
LEVELLED_ROADS_SIDECAR = "o4_levelled_roads.json"

#: The DSF step's colour-harmonisation record (``O4_Imagery_Utils``), kept
#: between builds of the tile.
COLOR_FIELD_FILE = "color_field.json"


def step_record_file(build_dir, lat, lon):
    """The tile's step record (``O4_Step_Reuse``; a rebuild file)."""
    return rebuild_path(build_dir, lat, lon, os.path.basename(
        tile_record_path("", lat, lon, "steps")))


def levelled_roads_file(build_dir, lat, lon):
    """The tile's levelled-roads sidecar (written by ``O4_Vector_Map``,
    read by ``O4_Mesh_Utils``; a rebuild file)."""
    return rebuild_path(build_dir, lat, lon, LEVELLED_ROADS_SIDECAR)


#: Rebuild files whose name does not carry the tile (one per build folder;
#: ``O4_Rebuild_Cache.is_rebuild_name``).
UNTAGGED_REBUILD_NAMES = (LEVELLED_ROADS_SIDECAR, COLOR_FIELD_FILE)
