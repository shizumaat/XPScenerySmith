# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_submodules, collect_all

# ---------------------------------------------------------------------------
# PROJ data: each bundled libproj gets the proj.db it shipped with
# (docs/specs/proj-runtime-robustness-spec.md).  pyproj's own wheel data is
# collected by PyInstaller's pyproj hook into pyproj/proj_dir/share/proj; the
# freeze machine's system proj.db is NEVER overlaid on it (a third, unrelated
# version).  GDAL's libproj is a SECOND runtime with its own database, so its
# data directory is resolved here, from the freeze venv, and bundled beside it.
# ---------------------------------------------------------------------------
def get_gdal_proj_dir():
    """Return GDAL's own PROJ data directory in the freeze venv, or None."""
    try:
        import osgeo
        import osgeo.osr
    except ImportError:
        return None
    wheel_dir = os.path.join(os.path.dirname(osgeo.__file__), "data", "proj")
    if os.path.isfile(os.path.join(wheel_dir, "proj.db")):
        return wheel_dir
    for path in osgeo.osr.GetPROJSearchPaths() or []:
        if path and os.path.isfile(os.path.join(path, "proj.db")):
            return path
    raise SystemExit(
        "ERROR: osgeo is installed in the freeze environment but no proj.db "
        "was found in osgeo/data/proj or osr.GetPROJSearchPaths() — refusing "
        "to ship a guessed PROJ database."
    )

gdal_proj_dir = get_gdal_proj_dir()
if gdal_proj_dir is None:
    print("NOTICE: no osgeo in the freeze environment — bundling no GDAL PROJ data.")
else:
    print(f"Bundling GDAL proj data from: {gdal_proj_dir}")

# Destination inside the bundle mirrors the path O4_Proj_Runtime expects:
#   sys._MEIPASS / osgeo / data / proj
gdal_proj_datas = (
    [(gdal_proj_dir, os.path.join("osgeo", "data", "proj"))]
    if gdal_proj_dir else []
)

# ---------------------------------------------------------------------------
# auto_patch_v2 LAW TABLES (RULINGS 2026-09-03e): the law is DATA — TOML
# files beside the package, read through ``Path(__file__).parent``.  PyInstaller
# collects only Python modules into the PYZ, so the tables are bundled as
# datas at the SAME relative path (``_internal/auto_patch_v2/law/*.toml``,
# ``.../classify/rules.toml``); a bundle without them fails LOUDLY at first
# use (``law_tables_digest()['sha256'] is None`` → the v2 worker refuses,
# ``LawError("law table missing")`` in the loader) — v2 never falls back
# to v1.  ``collect_submodules`` pins every v2 module into the PYZ: the
# tile driver imports the package lazily, per engine selection.
# ---------------------------------------------------------------------------
import glob as _glob

# ELEVATION ACCESS STRATEGIES register on import and are looked up BY KEY
# (``access_strategy=`` in a Providers/Elevation/*.elv file): a strategy
# module the static scan missed is a provider silently lost in the frozen
# app (the #344 class).  ``elevation_access.strategies`` imports each one
# statically, which is what carries them; naming every module file here is
# the belt.  Listed from the files, not by importing the package, so the
# spec never runs engine code.
elevation_access_hidden = sorted(
    os.path.splitext(os.path.relpath(f, "src"))[0].replace(os.sep, ".")
    for f in _glob.glob(os.path.join("src", "elevation_access", "**", "*.py"),
                        recursive=True)
    if os.path.basename(f) != "__init__.py")
if len(elevation_access_hidden) < 30:
    raise SystemExit(
        f"ERROR: expected the elevation_access package under src/ "
        f"(28 strategy modules + the shared ones), found "
        f"{len(elevation_access_hidden)} module(s).")
v2_law_datas = (
    [(f, os.path.join("auto_patch_v2", "law"))
     for f in sorted(_glob.glob(os.path.join("src", "auto_patch_v2", "law", "*.toml")))]
    + [(f, os.path.join("auto_patch_v2", "classify"))
       for f in sorted(_glob.glob(os.path.join("src", "auto_patch_v2", "classify", "*.toml")))]
)
if len(v2_law_datas) < 11:
    raise SystemExit(
        f"ERROR: expected the ten auto_patch_v2 law tables "
        f"+ classify/rules.toml under src/auto_patch_v2, "
        f"found {len(v2_law_datas)} — refusing to freeze "
        f"an engine whose v2 cannot load its law.")

# ---------------------------------------------------------------------------
# THE PARTITION CACHE'S CODE DIGEST (issue #362).  A frozen engine has no
# source files, so ``partition_cache.code_digest`` used the APP VERSION and
# every update cold-started every user's pack partition (OTHH: ~500 s).  The
# digest of the reading's own sources is taken HERE, from the files
# PyInstaller is about to compile, by the engine's own function — executed
# with ``runpy`` from its one stdlib-only file, never by importing the
# package — and bundled beside the module that reads it
# (``_internal/auto_patch_v2/airport/partition_code.sha256``).  A freeze that
# cannot take it REFUSES (``write_freeze_digest`` raises): the engine would
# silently fall back to keying on the version.
# ---------------------------------------------------------------------------
import runpy as _runpy
_partition_digest_file = _runpy.run_path(
    os.path.join("src", "auto_patch_v2", "airport", "partition_code.py")
)["write_freeze_digest"]("src", os.path.join("build", "o4_partition_code"))
print(f"Partition cache code digest: "
      f"{open(_partition_digest_file).read().strip()}")
v2_law_datas = v2_law_datas + [
    (_partition_digest_file, os.path.join("auto_patch_v2", "airport"))]

# THE V2 STAGE CACHE'S CODE DIGESTS (issue #842) — the same mechanism, one
# digest per cached stage (classify, planar, flat_site, road_profile,
# shapes), one ``stage digest`` line each, bundled beside the module that
# reads it (``_internal/auto_patch_v2/pipeline/stage_code.sha256``).
_stage_digest_file = _runpy.run_path(
    os.path.join("src", "auto_patch_v2", "pipeline", "stage_code.py")
)["write_freeze_digest"]("src", os.path.join("build", "o4_stage_code"))
print("Stage cache code digests: "
      + open(_stage_digest_file, encoding="ascii").read().strip().replace("\n", ", "))
v2_law_datas = v2_law_datas + [
    (_stage_digest_file, os.path.join("auto_patch_v2", "pipeline"))]

# THE PER-FILE READINGS' CODE DIGESTS (#2176) — the same mechanism, one
# digest per reading kind (the modules that reading runs), bundled beside the
# module that reads it (``_internal/auto_patch_v2/airport/
# file_readings_code.sha256``).
_file_readings_digest_file = _runpy.run_path(
    os.path.join("src", "auto_patch_v2", "airport", "file_readings_code.py")
)["write_freeze_digest"]("src", os.path.join("build", "o4_file_readings_code"))
print("Per-file readings code digests: "
      + open(_file_readings_digest_file, encoding="ascii").read().strip().replace("\n", ", "))
v2_law_datas = v2_law_datas + [
    (_file_readings_digest_file, os.path.join("auto_patch_v2", "airport"))]

# THE OBJECT STAGE REUSE'S CODE DIGEST (issue #879) — the same mechanism for
# the object stage after the mesh, bundled beside the module that reads it
# (``_internal/object_stage_code.sha256``, beside ``O4_Object_Stage_Code``).
_object_stage_digest_file = _runpy.run_path(
    os.path.join("src", "O4_Object_Stage_Code.py")
)["write_freeze_digest"]("src", os.path.join("build", "o4_object_stage_code"))
print(f"Object stage code digest: "
      f"{open(_object_stage_digest_file, encoding='ascii').read().strip()}")
v2_law_datas = v2_law_datas + [
    (_object_stage_digest_file, ".")]

# THE DDS CACHE'S CODE DIGEST — the in-process encoder's modules, bundled
# beside the module that reads it (``_internal/dds_code.sha256``).
_dds_digest_file = _runpy.run_path(
    os.path.join("src", "O4_DDS_Code.py")
)["write_freeze_digest"]("src", os.path.join("build", "o4_dds_code"))
print(f"DDS encoder code digest: "
      f"{open(_dds_digest_file, encoding='ascii').read().strip()}")
v2_law_datas = v2_law_datas + [(_dds_digest_file, ".")]

# THE TILE STEPS' CODE DIGESTS (issue #836) — the same mechanism, one
# digest per reusable tile step (vector, mesh, masks: each step's own
# import closure and the law tables), one ``step digest`` line each,
# bundled beside the module that reads it
# (``_internal/step_code.sha256``, beside ``O4_Step_Code``).
_step_digest_file = _runpy.run_path(
    os.path.join("src", "O4_Step_Code.py")
)["write_freeze_digest"]("src", os.path.join("build", "o4_step_code"))
print("Tile step code digests: "
      + open(_step_digest_file, encoding="ascii").read().strip().replace("\n", ", "))
v2_law_datas = v2_law_datas + [(_step_digest_file, ".")]

# THE PATCH FRESHNESS GATE'S CODE DIGEST (issue #346) — the same mechanism,
# over the whole engine source: without it a frozen engine's patches key on
# the version string alone (``_internal/auto_patch/engine_code.sha256``).
_engine_digest_file = _runpy.run_path(
    os.path.join("src", "auto_patch", "provenance_code.py")
)["write_freeze_digest"]("src", os.path.join("build", "o4_engine_code"))
print(f"Engine code digest: {open(_engine_digest_file).read().strip()}")
v2_law_datas = v2_law_datas + [(_engine_digest_file, "auto_patch")]
# THE PATCH BUILD'S CODE CLOSURE (#880): the ``o4_code`` freshness stamp
# keys on the modules the patch build imports (and the law tables), not the
# whole tree; bundled beside ``provenance_code.py``.  REFUSES like the rest.
_patch_digest_file = _runpy.run_path(
    os.path.join("src", "auto_patch", "provenance_code.py")
)["write_patch_freeze_digest"]("src", os.path.join("build", "o4_patch_code"))
print(f"Patch code digest: {open(_patch_digest_file).read().strip()}")
v2_law_datas = v2_law_datas + [(_patch_digest_file, "auto_patch")]
# THE CONFIG GATE TABLE (#1321): the ``o4_cfg`` digest enumerates config.py's
# ``O4_`` gates by parsing its source, which a frozen engine does not ship;
# without this table its digest said ``introspect:unavailable`` and no patch
# built by the source engine was ever reused.  Regenerated from source on
# every freeze, bundled beside the module that reads it
# (``_internal/auto_patch/config_gates.json``).  REFUSES like the rest.
_config_gates_file = _runpy.run_path(
    os.path.join("src", "auto_patch", "config_gates.py")
)["write_freeze_gates"]("src", os.path.join("build", "o4_config_gates"))
print(f"Config gate table: {_config_gates_file}")
v2_law_datas = v2_law_datas + [(_config_gates_file, "auto_patch")]

# highspy (the HiGHS QP behind the runway family's final projection,
# ``auto_patch_v2/solve/project.py``, RULINGS 2026-09-09ae) is imported
# lazily inside the solve, so the static import scan never sees it: the
# 1.0.298 engine froze without it and every v2 airport failed at
# "No module named 'highspy'" (HECA, LERM; owner 2026-09-10).  collect_all
# pins the package, its compiled core and libhighs.
highspy_datas, highspy_binaries, highspy_hidden = collect_all('highspy')

# THE LERC CODECS (owner RULINGS 2026-09-12as (3)).  ``src/O4_LERC_Decode.py``
# is reached only through the ``--lerc-decode`` argv branch, and tifffile
# delegates the LERC decode to imagecodecs' compiled ``_lerc`` extension —
# a codec the static scan cannot infer from ``tifffile`` alone (the highspy
# precedent: a package PyInstaller never sees is a package the engine ships
# without, and the failure shows up as silently degraded terrain, not a
# traceback).  collect_all pins each package, its data and its extensions.
tifffile_datas, tifffile_binaries, tifffile_hidden = collect_all('tifffile')
imagecodecs_datas, imagecodecs_binaries, imagecodecs_hidden = collect_all('imagecodecs')
# ispc_texcomp: the in-process DDS encoder (O4_DDS_Encode), imported lazily
# inside a function, so the static scan cannot see it.
ispc_datas, ispc_binaries, ispc_hidden = collect_all('ispc_texcomp')
for _codec in ('imagecodecs._lerc', 'imagecodecs._shared'):
    if _codec not in imagecodecs_hidden:
        imagecodecs_hidden.append(_codec)

# THE ASYNC IMAGERY FETCHER (imagery-fetch-spec §5, RULINGS 2026-10-17c).
# ``O4_Imagery_Fetch`` (ported from OrthoStudio XP) and its ``curl_cffi``
# are imported only when O4_IMAGERY_FETCHER=async, inside a function, so the
# static scan never sees them (the highspy precedent).  collect_all pins
# curl_cffi with its ``_wrapper`` extension, which carries libcurl itself
# (no separate libcurl dylib/dll ships in the wheel).
curl_cffi_datas, curl_cffi_binaries, curl_cffi_hidden = collect_all('curl_cffi')

a = Analysis(
    ['Ortho4XP.py'],
    pathex=['src'],
    binaries=highspy_binaries + tifffile_binaries + imagecodecs_binaries
             + curl_cffi_binaries + ispc_binaries,
    datas=[
        ('./Utils',               './Ortho4XP_Data/Utils'),
        ('./Extents',             './Ortho4XP_Data/Extents'),
        ('./Filters',             './Ortho4XP_Data/Filters'),
        ('./Licence',             './Ortho4XP_Data/Licence'),
        ('./Previews',            './Ortho4XP_Data/Previews'),
        ('./Providers',           './Ortho4XP_Data/Providers'),
        ('community_server.txt',  './Ortho4XP_Data/'),
        ('overpass_servers.txt',  './Ortho4XP_Data/'),
    ] + gdal_proj_datas + v2_law_datas + highspy_datas + tifffile_datas
      + imagecodecs_datas + curl_cffi_datas + ispc_datas,
    hiddenimports=(collect_submodules('PIL') + collect_submodules('auto_patch_v2')
                   # the patch library (#1699 phase 2) and tile bundles:
                   # their engine commands import them inside functions
                   + collect_submodules('patch_library') + collect_submodules('tile_bundle')
                   + elevation_access_hidden
                   # ``o4_engine.parallel.STEP_FETCH_SUBSYSTEMS`` resolves its
                   # fetch predicates BY NAME (``__import__``), which the
                   # static scan cannot see.  The auto_patch one lives in
                   # ``build_support`` (statically imported by the driver, so
                   # this is a belt); until 2026-10-04 it named
                   # ``auto_patch.osm_load``, which NO import reached after
                   # the round-1 seam cut, so by the static closure a frozen
                   # engine would not carry it — and the scheduler reads an
                   # unresolvable predicate as "never cached".
                   + ['auto_patch.build_support']
                   + highspy_hidden + tifffile_hidden + imagecodecs_hidden
                   # O4_IMAGERY_FETCHER=async: imported inside a function
                   + curl_cffi_hidden
                   + ['O4_Imagery_Fetch', 'O4_Imagery_Certs', 'certifi',
                      'O4_Imagery_Fetch_Selfcheck']
                   + ispc_hidden + ['O4_DDS_Encode', 'O4_DDS_Mips', 'O4_DDS_Refine']
                   # O4_Scenery_Packs is imported at TOP LEVEL by every
                   # consumer, so PyInstaller would find it anyway; named
                   # here as a belt because the whole build's honouring of
                   # scenery_packs.ini (RULINGS 2026-09-17b) rides on it
                   # and a missing module is a silent frozen-only break.
                   # LAS tiles (las_tile_index, #130): imported inside
                   # the strategy, so the static scan never sees it.
                   + collect_submodules('laspy')
                   # LAZ point clouds (USGS LPC rung, #153): laspy finds
                   # its Rust backend at run time, never by import.
                   + collect_submodules('lazrs')
                   + ['O4_LERC_Decode', 'O4_Scenery_Packs',
                      # imported inside a function (O4_Proj_Runtime, #121)
                      'truststore']),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
# Vendored *.whl files under Utils/ are INSTALL-TIME artifacts (they build the
# venv this freeze runs in); nothing at runtime opens one (grep 2026-09-17:
# zero references in src/).  Shipped inside a signed mac app they fail
# notarization: Apple's notary unpacks archives and found 23 unsigned Mach-Os
# inside Utils/mac/numpy-*.whl (submission 0e71fbdf, status Invalid), which no
# codesign pass can reach.  Dropped at the derivation site.
a.datas = [d for d in a.datas if not d[0].lower().endswith('.whl')]

# SLIM BUNDLE (owner 2026-10-30): the engine reads nothing below, so it does
# not ship. PROJ's optional datum/geoid grids (*.tif, ~760 MB of proj-data)
# -- the engine never asks PROJ for a grid shift; proj.db stays.  The Tk-era
# Earth preview tiles (two identical ~22 MB copies, read by no module).  The
# Triangle C sources and build files under Utils (the GPL source offer is
# the release's source archive, not the bundle).
def _shipped(dest):
    d = dest.replace('\\', '/')
    if d.startswith('osgeo/data/proj/') and d.lower().endswith('.tif'):
        return False
    for drop in ('Ortho4XP_Data/Utils/Earth/', 'Ortho4XP_Data/Previews/',
                 'Ortho4XP_Data/Utils/src/', 'Ortho4XP_Data/Utils/toolchains/'):
        if d.startswith(drop):
            return False
    return d != 'Ortho4XP_Data/Utils/CMakeLists.txt'

a.datas = [d for d in a.datas if _shipped(d[0])]


pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    # hash_seed=0: the bootloader starts the embedded interpreter with a
    # pinned string-hash seed (same effect as PYTHONHASHSEED=0, which an
    # engine spawned by the app never receives from a shell).  BOTH frozen
    # engines carry the same belt — Ortho4XP_Qt.spec has had it since the
    # Qt bundle was first frozen, and this is the engine the mac app runs.
    # Deterministic builds are primarily guaranteed by source-level
    # ordering pins in auto_patch; this is defense in depth.
    [('hash_seed=0', None, 'OPTION')],
    exclude_binaries=True,
    # The process name every engine process shows (Activity Monitor, ps):
    # owner 2026-11-18 (#2164).  Workers and the resource tracker re-exec
    # sys.executable, so they carry it too.
    name='XPTerrainBuilderEngine',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='XPTerrainBuilderEngine',
)
